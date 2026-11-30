"""Task 20: thinking text never reaches the next model; exhaustion fails loud and is not retried."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from evoharness import APIBackend, CachedBackend, EmptyResponse, Genome, ModelSpec, Response, Task, run_genome
from evoharness.executor import run_react_node
from evoharness.llm import PromptTooLong, ThinkingExhausted, is_transient, strip_thinking
from evoharness.tools.base import ToolRegistry
from evoharness.tools.builtin import ReadFileTool

NESTED = "<think>outer<think>inner</think>SECRET"


def reply(content="Answer: 18", *, reasoning=None, tin=100, tout=20, finish="stop"):
    msg = SimpleNamespace(content=content, reasoning_content=reasoning)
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
