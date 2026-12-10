"""Task 20: thinking text never reaches the next model; exhaustion fails loud and is not retried."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from evoharness import APIBackend, CachedBackend, EmptyResponse, Genome, ModelSpec, Response, Task, run_genome
from evoharness.executor import AgentError, run_react_node
from evoharness.llm import PromptTooLong, ThinkingExhausted, is_transient, strip_thinking
from evoharness.tools.base import ExecutionContext, ToolRegistry
from evoharness.tools.builtin import ReadFileTool

NESTED = "<think>outer<think>inner</think>SECRET"


def reply(content="Answer: 18", *, reasoning=None, tin=100, tout=20, finish="stop", tool_calls=None):
    msg = SimpleNamespace(content=content, reasoning_content=reasoning, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=tin, completion_tokens=tout))


class Stripper(unittest.TestCase):
    def test_table(self):
        cases = {
            "<think>a</think>Answer: 3": "Answer: 3",
            "<think>a</think>x<think>b</think>y": "xy",
            "<THINK>a</Think>Answer: 3": "Answer: 3",
            "<think>line1\nline2</think>Answer: 3": "Answer: 3",
            "<think>abc": "",                       # unterminated: fail closed
            "ok<think>abc": "ok",
            "x</think>Answer: 3": "Answer: 3",      # opening tag lost to the chat template
            "a</think>b</think>c": "c",
            "no tags at all": "no tags at all",
            "before <think>x</think> after": "before  after",
            "<thinking>kept</thinking>": "<thinking>kept</thinking>",  # only <think> is handled
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(strip_thinking(raw), want)

    def test_nested_or_malformed_nesting_fails_closed(self):
        cases = {
            NESTED: "",
            "a" + NESTED: "a",
            "a<think>b<think>c</think>d</think>SECRET": "a",
            "<think>x<think>y": "",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                out = strip_thinking(raw)
                self.assertEqual(out, want)
                self.assertNotIn("SECRET", out)

    def test_idempotent(self):
        for raw in (NESTED, "<think>a</think>b", "x</think>y"):
            once = strip_thinking(raw)
            self.assertEqual(strip_thinking(once), once)

    def test_response_strips_at_construction(self):
        self.assertEqual(Response("<think>SECRET</think>Answer: 3", 1, 1, 0.0).text, "Answer: 3")
        self.assertEqual(Response(NESTED, 1, 1, 0.0).text, "")


class FakeBackend:
    def __init__(self, outputs):
        self.outputs, self.prompts = outputs, []

    def complete(self, prompt, model, sample=0):
        self.prompts.append(prompt)
        n = len(self.prompts) - 1
        return Response(self.outputs[min(n, len(self.outputs) - 1)], 5, 5, 0.0)


class ReachesNextModel(unittest.TestCase):
    def run_chain(self, node0_text):
        backend = FakeBackend([node0_text, "Answer: 3"])
        g = Genome([0, 0], [0, 0], {(0, 1)})
        res = run_genome(g, Task("q", ""), backend, [ModelSpec("m", 0, 0)], ["role"])
        return backend, res

    def test_judge_prompt_and_outputs_never_contain_thinking(self):
        for text in ("<think>SECRET</think>Answer: 3", NESTED):
            with self.subTest(text=text):
                backend, res = self.run_chain(text)
                self.assertNotIn("SECRET", backend.prompts[1])
                self.assertTrue(all("SECRET" not in v and "<think>" not in v for v in res.outputs.values()))

    def test_react_second_turn_and_final_have_no_thinking(self):
        call = {"id": "t1", "type": "function",
                "function": {"name": "read_file", "arguments": json.dumps({"path": "f.txt"})}}
        script = [Response("<think>SECRET</think>", 1, 1, 0.0, tool_calls=[call]),  # tool-call-only reply is valid
                  Response(NESTED + " Answer: 9", 1, 1, 0.0)]
        seen = []

        class B:
            def complete_messages(self, messages, model, sample=0, tools=None, tool_choice=None):
                seen.append(json.dumps(messages))
                return script.pop(0)

            def complete(self, prompt, model, sample=0):
                raise AssertionError

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "f.txt").write_text("x")
            from evoharness.tools.base import ExecutionContext
            reg = ToolRegistry()
            reg.register(ReadFileTool())
            out = run_react_node(0, "q", ModelSpec("m", 0, 0), 0, B(), reg, None, ExecutionContext(cwd=Path(d)))
        self.assertNotIn("SECRET", seen[1])
        self.assertNotIn("SECRET", out.text)


class CachePaths(unittest.TestCase):
    def test_legacy_persisted_thinking_is_stripped_on_load_and_hit(self):
        model = ModelSpec("m", 1, 1)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.jsonl"
            inner = FakeBackend([NESTED])
            first = CachedBackend(inner, cache_path=path)
            key = first.key("p", model, 0)
            path.write_text(json.dumps(dict(key=key, text="<think>a</think>Answer: 3 " + NESTED, input_tokens=1,
                                            output_tokens=1, cost=0.0, price_in=1, price_out=1)) + "\n")
            cb = CachedBackend(inner, cache_path=path)
            hit = cb.complete("p", model, 0)
            self.assertNotIn("SECRET", hit.text)
            self.assertEqual(hit.text, "Answer: 3 ")
            repriced = cb.complete("p", ModelSpec("m", 2, 2), 0)  # repricing rebuilds the Response
            self.assertEqual(repriced.text, "Answer: 3 ")
            self.assertEqual(inner.prompts, [])
            # a freshly persisted line round-trips equal
            cb.complete("other", model, 0)
            again = CachedBackend(inner, cache_path=path)
            self.assertNotIn("SECRET", again.complete("other", model, 0).text)

    def test_executor_with_cache_never_forwards_thinking(self):
        with tempfile.TemporaryDirectory() as d:
            cb = CachedBackend(FakeBackend([NESTED, "Answer: 3"]), cache_path=Path(d) / "c.jsonl")
            g = Genome([0, 0], [0, 0], {(0, 1)})
            res = run_genome(g, Task("q", ""), cb, [ModelSpec("m", 0, 0)], ["role"])
            self.assertTrue(all("SECRET" not in v for v in res.outputs.values()))
            self.assertNotIn("SECRET", cb.inner.prompts[1])


class ApiBackendExhaustion(unittest.TestCase):
    def setUp(self):
        self.completion = Mock(return_value=reply())
        mod = patch.dict(sys.modules, {"litellm": SimpleNamespace(completion=self.completion)})
        mod.start()
        self.addCleanup(mod.stop)
        self.sleeps = []
        self.model = ModelSpec("ollama_chat/m", 0, 0)

    def backend(self, **kw):
        kw.setdefault("sleep", self.sleeps.append)
        return APIBackend(**kw)

    def test_split_reasoning_tags_retry_then_empty_response(self):
        tc = SimpleNamespace(id="t1", function=SimpleNamespace(name="read_file", arguments='{"path":"SECRET"}'))
        for tag in ("<think>", "</think>", "<ThInK>", "</ThInK>"):
            for content, calls in (("SECRET", None), ("SECRET", [tc]), ("", None)):
                with self.subTest(tag=tag, content=content, tools=bool(calls)):
                    self.completion.reset_mock()
                    self.sleeps.clear()
                    self.completion.return_value = reply(content, reasoning="bad " + tag, tool_calls=calls,
                                                         tin=39, tout=473, finish="length")
                    with self.assertRaisesRegex(EmptyResponse, "malformed thinking") as cm:
                        self.backend(max_tokens=700).complete(
                            "q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=512))
                    self.assertTrue(is_transient(cm.exception))
                    self.assertNotIn("SECRET", str(cm.exception))
                    self.assertEqual(self.completion.call_count, 3)
                    self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_split_reasoning_retry_recovers_without_forwarding_rejected_reply(self):
        self.completion.side_effect = [reply("SECRET", reasoning="outer<think>inner"),
                                       reply("Answer: 18"), reply("Answer: 18")]
        g = Genome([0, 0], [0, 0], {(0, 1)})
        result = run_genome(g, Task("q", "18"), self.backend(), [self.model], ["role"])
        self.assertEqual(result.outputs, {0: "Answer: 18", 1: "Answer: 18"})
        self.assertEqual(self.completion.call_count, 3)
        judge = self.completion.call_args.kwargs["messages"]
        self.assertIn("Answer: 18", json.dumps(judge))
        self.assertNotIn("SECRET", json.dumps(judge))

    def test_split_reasoning_terminal_error_names_agent_and_model(self):
        self.completion.return_value = reply("SECRET", reasoning="outer<think>inner")
        with self.assertRaises(AgentError) as cm:
            run_genome(Genome([0], [0], set()), Task("q", ""), self.backend(), [self.model], ["role"])
        self.assertIn("agent 0", str(cm.exception))
        self.assertIn(self.model.name, str(cm.exception))
        self.assertIsInstance(cm.exception.__cause__, EmptyResponse)
        self.assertNotIn("SECRET", str(cm.exception))
        self.assertEqual(self.completion.call_count, 3)

    def test_split_reasoning_react_never_appends_or_executes_rejected_reply(self):
        bad_tc = SimpleNamespace(id="bad", function=SimpleNamespace(name="read_file", arguments='{"path":"SECRET"}'))
        good_tc = SimpleNamespace(id="good", function=SimpleNamespace(name="read_file", arguments='{"path":"f.txt"}'))
        for final_synthesis in (False, True):
            with self.subTest(final_synthesis=final_synthesis):
                script = [reply("SECRET", reasoning="bad<think>", tool_calls=[bad_tc]),
                          reply("", tool_calls=[good_tc])]
                if final_synthesis:
                    script.append(reply("", tool_calls=[good_tc]))
                script.extend([reply("SECRET", reasoning="bad</think>", tool_calls=[bad_tc]), reply("Answer: 18")])
                seen = []

                def complete(seen=seen, script=script, **params):
                    seen.append(json.dumps(params["messages"]))
                    return script.pop(0)

                self.completion.reset_mock()
                self.completion.side_effect = complete
                reg = ToolRegistry()
                reg.register(ReadFileTool())
                with tempfile.TemporaryDirectory() as d:
                    (Path(d) / "f.txt").write_text("safe")
                    with patch.object(reg, "execute", wraps=reg.execute) as execute:
                        out = run_react_node(0, "q", self.model, 0, self.backend(), reg, None,
                                             ExecutionContext(cwd=Path(d)), max_tool_turns=2)
                    execute.assert_called_once()
                    self.assertEqual(execute.call_args.args[:2], ("read_file", {"path": "f.txt"}))
                self.assertEqual(out.text, "Answer: 18")
                self.assertTrue(all("SECRET" not in messages for messages in seen))
                self.assertNotIn("SECRET", json.dumps(out.tool_calls))
                self.assertEqual(script, [])
                if final_synthesis:
                    self.assertIn("Turn limit reached.", seen[-1])

    def test_split_reasoning_is_never_cached(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.jsonl"
            cb = CachedBackend(self.backend(), cache_path=path)
            self.completion.return_value = reply("SECRET", reasoning="bad<think>")
            with self.assertRaises(EmptyResponse):
                cb.complete("q", self.model)
            self.assertEqual(len(cb), 0)
            self.assertFalse(path.exists())
            self.completion.side_effect = [reply("SECRET", reasoning="bad</think>"), reply("Answer: 18")]
            self.assertEqual(cb.complete("q", self.model).text, "Answer: 18")
            self.assertEqual(len(cb), 1)
            self.assertNotIn("SECRET", path.read_text())
            self.assertEqual(len(path.read_text().splitlines()), 1)
            self.completion.reset_mock()
            for cache in (cb, CachedBackend(cb.inner, cache_path=path)):
                self.assertEqual(cache.complete("q", self.model).text, "Answer: 18")
            self.completion.assert_not_called()

    def test_pre_fix_api_cache_entry_is_not_reused(self):
        b = self.backend()
        settings = b._settings(self.model)
        for key in ("timeout", "num_retries", "stream"):
            settings.pop(key, None)
        old_fp = hashlib.sha256(json.dumps(settings, sort_keys=True, default=str).encode()).hexdigest()
        old_key = CachedBackend.key("q", self.model, 0, old_fp)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.jsonl"
            path.write_text(json.dumps(dict(key=old_key, text="SECRET", input_tokens=1, output_tokens=1,
                                            cost=0, price_in=0, price_out=0)) + "\n")
            cb = CachedBackend(b, cache_path=path)
            self.assertEqual(cb.complete("q", self.model).text, "Answer: 18")
            self.completion.assert_called_once()
            self.assertEqual(cb.hits, 0)
            self.assertNotIn("SECRET", path.read_text().splitlines()[-1])

    def test_effective_output_limit_prevents_false_context_exhaustion(self):
        for alias in ("max_tokens", "max_completion_tokens", "num_predict"):
            with self.subTest(alias=alias):
                self.completion.reset_mock()
                self.completion.return_value = reply("", reasoning="thinking", tin=39, tout=473, finish="length")
                with self.assertRaises(ThinkingExhausted):
                    self.backend(extra_params={alias: 473}).complete(
                        "q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=512))
                self.assertEqual(self.completion.call_count, 1)
                self.assertEqual(self.sleeps, [])

    def test_num_predict_is_ignored_off_ollama(self):
        self.completion.return_value = reply("", reasoning="thinking", tout=40)
        with self.assertRaises(EmptyResponse):
            self.backend(extra_params={"num_predict": 40}, retries=0).complete("q", ModelSpec("openai/x", 0, 0))
        self.assertEqual(self.completion.call_args.kwargs["num_predict"], 40)
        self.assertNotIn("max_tokens", self.completion.call_args.kwargs)

    def test_model_num_ctx_is_still_checked_on_other_routes(self):
        self.completion.return_value = reply("partial", tin=39, tout=473, finish="length")
        with self.assertRaises(PromptTooLong):
            self.backend(max_tokens=700).complete("q", ModelSpec("openai/x", 0, 0, num_ctx=512))

    def test_extra_num_ctx_exhaustion_with_and_without_content(self):
        for content in ("partial", ""):
            with self.subTest(content=content):
                self.completion.reset_mock()
                self.sleeps.clear()
                self.completion.return_value = reply(content, reasoning="thinking", tin=39, tout=473, finish="length")
                with self.assertRaisesRegex(PromptTooLong, "during generation.*num_ctx 512"):
                    self.backend(max_tokens=700, extra_params={"num_ctx": 512}).complete("q", self.model)
                self.assertEqual(self.completion.call_count, 1)
                self.assertEqual(self.sleeps, [])

    def test_extra_num_ctx_conflict_is_rejected_before_completion(self):
        with self.assertRaisesRegex(ValueError, "num_ctx"):
            self.backend(extra_params={"num_ctx": 512}).complete(
                "q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=1024))
        self.completion.assert_not_called()

    def test_extra_num_ctx_allows_larger_context_and_output_limit_stop(self):
        self.completion.return_value = reply("partial", tin=39, tout=473, finish="length")
        for context, limit in ((4096, 700), (512, 473), (None, 700)):
            with self.subTest(context=context, limit=limit):
                self.assertEqual(self.backend(max_tokens=limit, extra_params={"num_ctx": context}).complete(
                    "q", self.model).text, "partial")

    def test_extra_output_limit_classifies_thinking_exhaustion(self):
        self.completion.return_value = reply("", reasoning="thinking", tout=40, finish="length")
        for route in ("ollama_chat/x", "ollama/x", "openai/x"):
            aliases = ("max_tokens", "max_completion_tokens", "num_predict")
            for alias in aliases if route != "openai/x" else aliases[:2]:
                with self.subTest(route=route, alias=alias):
                    self.completion.reset_mock()
                    self.sleeps.clear()
                    with self.assertRaises(ThinkingExhausted):
                        self.backend(extra_params={alias: 40}).complete("q", ModelSpec(route, 0, 0))
                    self.assertEqual(self.completion.call_count, 1)
                    self.assertEqual(self.sleeps, [])

    def test_thinking_is_stripped_and_reasoning_content_never_read(self):
        self.completion.return_value = reply("<think>a</think>Answer: 18", reasoning="hmm")
        self.assertEqual(self.backend().complete("q", self.model).text, "Answer: 18")
        self.completion.return_value = reply("Answer: 18", reasoning="SECRET")
        self.assertNotIn("SECRET", self.backend().complete("q", self.model).text)

    def test_thinking_filling_the_output_limit_is_one_non_transient_attempt(self):
        self.completion.return_value = reply("<think>blah", tout=40)
        with self.assertRaises(ThinkingExhausted):
            self.backend(max_tokens=40).complete("q", self.model)
        self.assertEqual(self.completion.call_count, 1)
        self.assertFalse(is_transient(ThinkingExhausted("x")))
        self.completion.reset_mock()
        self.completion.return_value = reply("", reasoning="long", tout=40)
        with self.assertRaises(ThinkingExhausted):
            self.backend(max_tokens=40).complete("q", self.model)
        self.assertEqual(self.completion.call_count, 1)

    def test_empty_below_the_limit_is_still_transient(self):
        self.completion.return_value = reply("<think>blah", tout=10)
        with self.assertRaises(EmptyResponse):
            self.backend(max_tokens=40, retries=2).complete("q", self.model)
        self.assertEqual(self.completion.call_count, 3)

    def test_no_output_limit_cannot_be_thinking_exhaustion(self):
        self.completion.return_value = reply("<think>blah", tout=9999)
        with self.assertRaises(EmptyResponse):
            self.backend(max_tokens=None, retries=0).complete("q", self.model)

    def test_extra_params_override_is_the_effective_limit(self):
        self.completion.return_value = reply("<think>blah", tout=40)
        b = self.backend(max_tokens=None, extra_params={"max_completion_tokens": 40})
        with self.assertRaises(ThinkingExhausted):
            b.complete("q", self.model)

    def test_context_exhaustion_beats_empty_classification_and_is_not_retried(self):
        # input 39 + output 473 = 512 = num_ctx, output limit 700, empty content with reasoning
        self.completion.return_value = reply("", reasoning="thinking", tin=39, tout=473, finish="length")
        model = ModelSpec("ollama_chat/m", 0, 0, num_ctx=512)
        with self.assertRaises(PromptTooLong):
            self.backend(max_tokens=700, retries=2).complete("q", model)
        self.assertEqual(self.completion.call_count, 1)
        self.assertEqual(self.sleeps, [])
        # same numbers but finish_reason says stop and the reply is empty: still context exhaustion
        self.completion.reset_mock()
        self.completion.return_value = reply("", reasoning="thinking", tin=39, tout=473, finish="stop")
        with self.assertRaises(PromptTooLong):
            self.backend(max_tokens=700, retries=2).complete("q", model)
        self.assertEqual(self.completion.call_count, 1)

    def test_context_exhaustion_with_text_and_no_limit(self):
        self.completion.return_value = reply("partial", tin=39, tout=473, finish="length")
        with self.assertRaises(PromptTooLong):
            self.backend(max_tokens=None).complete("q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=512))

    def test_ordinary_output_limit_stop_is_not_a_context_error(self):
        self.completion.return_value = reply("partial", tin=39, tout=473, finish="length")
        r = self.backend(max_tokens=473).complete("q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=512))
        self.assertEqual(r.text, "partial")
        self.completion.return_value = reply("partial", tin=39, tout=100, finish="length")
        r = self.backend(max_tokens=100).complete("q", ModelSpec("ollama_chat/m", 0, 0, num_ctx=4096))
        self.assertEqual(r.text, "partial")
