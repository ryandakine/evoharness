"""Task 20: Ollama request shape, frozen routing, cache identity, typed overflow. Real litellm, stub HTTP server."""
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch

from evoharness import APIBackend, CachedBackend, ModelSpec, Response
from evoharness.llm import EmptyResponse, PromptTooLong, ThinkingExhausted
from evoharness.mixed import resolve_mixed_models, validate_mixed

try:
    import litellm  # noqa: F401
    HAVE_LITELLM = True
except ImportError:  # pragma: no cover
    HAVE_LITELLM = False

# Captured from Ollama 0.32.5 (llama3.2, num_ctx 512, truncate:false, 1526-token prompt), 2026-11-29.
REAL_OVERFLOW = {"error": json.dumps({"error": {
    "code": 400, "type": "exceed_context_size_error", "n_prompt_tokens": 1526, "n_ctx": 512,
    "message": "request (1526 tokens) exceeds the available context size (512 tokens), try increasing it"}})}


class Stub:
    """Counts and records POST bodies; answers chat and generate with a canned (status, body)."""

    def __init__(self, status=200, body=None):
        self.status, self.body, self.requests = status, body, []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                if self.path.endswith(("/api/chat", "/api/generate", "/chat/completions")):
                    stub.requests.append(json.loads(raw))
                    status, body = stub.status, stub.body
                else:
                    status, body = 200, {}
                data = json.dumps(body if body is not None else {}).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def chat_ok(content="Answer: 18", prompt=39, out=5, done="stop", thinking=None):
    message = {"role": "assistant", "content": content}
    if thinking is not None:
        message["thinking"] = thinking
    return {"model": "m", "created_at": "2026-01-01T00:00:00Z", "message": message,
            "done": True, "done_reason": done, "prompt_eval_count": prompt, "eval_count": out}


@unittest.skipUnless(HAVE_LITELLM, "litellm not installed")
class Wire(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def serve(self, status=200, body=None):
        s = Stub(status, chat_ok() if body is None else body)
        self.addCleanup(s.close)
        return s

    def test_request_shape_for_ollama_chat(self):
        s = self.serve()
        b = APIBackend(api_base=s.base, max_tokens=1024, temperature=0, retries=0)
        b.complete("hi", ModelSpec("ollama_chat/qwen3:8b", 0, 0, num_ctx=512, think=False))
        (body,) = s.requests
        self.assertEqual(body["options"]["num_ctx"], 512)
        self.assertEqual(body["options"]["num_predict"], 1024)
        self.assertEqual(body["options"]["temperature"], 0)
        self.assertIs(body["think"], False)
        self.assertIs(body["truncate"], False)
        self.assertIs(body["shift"], False)
        self.assertNotIn("truncate", body["options"])
        self.assertNotIn("shift", body["options"])

    def test_think_unset_sends_no_think_key_and_other_providers_get_none_of_it(self):
        s = self.serve()
        b = APIBackend(api_base=s.base, retries=0)
        b.complete("hi", ModelSpec("ollama_chat/m", 0, 0))
        self.assertNotIn("think", s.requests[0])
        self.assertIs(s.requests[0]["truncate"], False)
        s2 = self.serve(body={"id": "x", "object": "chat.completion", "created": 1, "model": "x",
                              "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                                           "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        APIBackend(api_base=s2.base + "/v1", api_key="k", retries=0).complete("hi", ModelSpec("openai/x", 0, 0))
        for key in ("think", "num_ctx", "truncate", "shift"):
            self.assertNotIn(key, json.dumps(s2.requests[0]))

    def test_real_overflow_body_is_typed_and_attempted_once(self):
        for status in (400, 500):  # real Ollama sends 400; litellm 1.82 surfaced it as a retried 500
            with self.subTest(status=status):
                s = self.serve(status, REAL_OVERFLOW)
                sleeps = []
                b = APIBackend(api_base=s.base, retries=3, sleep=sleeps.append)
                with self.assertRaises(PromptTooLong) as cm:
                    b.complete("hello " * 1500, ModelSpec("ollama_chat/llama3.2:latest", 0, 0, num_ctx=512))
                self.assertEqual(len(s.requests), 1)
                self.assertEqual(sleeps, [])
                self.assertIn("1526", str(cm.exception))
                self.assertIn("512", str(cm.exception))

    def test_generation_hitting_the_window_is_typed(self):
        s = self.serve(body=chat_ok("x" * 10, prompt=39, out=473, done="length"))
        b = APIBackend(api_base=s.base, max_tokens=700, retries=2, sleep=self.sleeps.append)
        with self.assertRaises(PromptTooLong):
            b.complete("hi", ModelSpec("ollama_chat/m", 0, 0, num_ctx=512))
        self.assertEqual(len(s.requests), 1)
        s2 = self.serve(body=chat_ok("x" * 10, prompt=39, out=100, done="length"))
        r = APIBackend(api_base=s2.base, max_tokens=100, retries=2, sleep=self.sleeps.append).complete(
            "hi", ModelSpec("ollama_chat/m", 0, 0, num_ctx=4096))
        self.assertEqual(r.output_tokens, 100)
        self.assertEqual(self.sleeps, [])

    def test_http_nested_thinking_is_rejected(self):
        for route in ("ollama_chat/x", "ollama/x", "openai/x"):
            for content in ("<think>outer<think>inner</think>SECRET",
                            "<think>o<think>i</think>mid</think>SECRET2",
                            "<think>a</think>ok", "<think>never closed SECRET3",
                            "<think>a</think>mid<think>b</think>ok"):
                with self.subTest(route=route, content=content):
                    body = chat_ok(content)
                    if route.startswith("ollama/"):
                        body["response"] = body.pop("message")["content"]
                    elif route.startswith("openai/"):
                        body = {"id": "x", "object": "chat.completion", "created": 1, "model": "x",
                                "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                             "finish_reason": "stop"}],
                                "usage": {"prompt_tokens": 39, "completion_tokens": 5, "total_tokens": 44}}
                    s = self.serve(body=body)
                    self.sleeps.clear()
                    b = APIBackend(api_base=s.base + ("/v1" if route.startswith("openai/") else ""),
                                   api_key="stub", sleep=self.sleeps.append)
                    if "SECRET" in content:
                        pattern = "malformed thinking" if "SECRET3" not in content else "no text or tool calls"
                        with self.assertRaisesRegex(EmptyResponse, pattern) as cm:
                            b.complete("hi", ModelSpec(route, 0, 0))
                        self.assertNotIn("SECRET", str(cm.exception))
                        self.assertEqual(len(s.requests), 3)
                        self.assertEqual(self.sleeps, [1.0, 2.0])
                    else:
                        out = b.complete("hi", ModelSpec(route, 0, 0))
                        self.assertEqual(out.text, "midok" if "mid" in content else "ok")
                        self.assertEqual(len(s.requests), 1)
                        self.assertEqual(self.sleeps, [])

    def test_extra_params_num_ctx_exhaustion_is_not_retried(self):
        s = self.serve(body=chat_ok("partial", prompt=39, out=473, done="length"))
        b = APIBackend(api_base=s.base, max_tokens=700, extra_params={"num_ctx": 512}, sleep=self.sleeps.append)
        with self.assertRaisesRegex(PromptTooLong, "during generation.*num_ctx 512"):
            b.complete("hi", ModelSpec("ollama_chat/m", 0, 0))
        self.assertEqual(len(s.requests), 1)
        self.assertEqual(s.requests[0]["options"]["num_ctx"], 512)
        self.assertEqual(self.sleeps, [])

    def test_conflicting_explicit_num_ctx_fails_before_request(self):
        s = self.serve()
        b = APIBackend(api_base=s.base, extra_params={"num_ctx": 512}, sleep=self.sleeps.append)
        with self.assertRaisesRegex(ValueError, "num_ctx"):
            b.complete("hi", ModelSpec("ollama_chat/m", 0, 0, num_ctx=1024))
        self.assertEqual(s.requests, [])
        self.assertEqual(self.sleeps, [])

    def test_effective_num_ctx_controls_empty_reply_classification(self):
        s = self.serve(body=chat_ok("", thinking="ordinary reasoning", prompt=39, out=473, done="length"))
        b = APIBackend(api_base=s.base, max_tokens=700, extra_params={"num_ctx": 512}, sleep=self.sleeps.append)
        with self.assertRaises(PromptTooLong):
            b.complete("hi", ModelSpec("ollama_chat/m", 0, 0))
        self.assertEqual(len(s.requests), 1)
        self.assertEqual(self.sleeps, [])

    def test_extra_output_limit_beats_implicit_default_on_wire(self):
        for alias in ("max_completion_tokens", "num_predict"):
            with self.subTest(alias=alias):
                s = self.serve(body=chat_ok("", thinking="ordinary reasoning", out=40, done="length"))
                self.sleeps.clear()
                b = APIBackend(api_base=s.base, extra_params={alias: 40}, sleep=self.sleeps.append)
                with self.assertRaises(ThinkingExhausted):
                    b.complete("hi", ModelSpec("ollama_chat/m", 0, 0))
                self.assertEqual(len(s.requests), 1)
                self.assertEqual(s.requests[0]["options"]["num_predict"], 40)
                self.assertEqual(self.sleeps, [])


@unittest.skipUnless(HAVE_LITELLM and os.environ.get("EVOHARNESS_OLLAMA"), "set EVOHARNESS_OLLAMA for live tests")
class LiveOllama(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def test_live_oversized_prompt_raises_prompt_too_long(self):
        b = APIBackend(api_base=os.environ["EVOHARNESS_OLLAMA"], sleep=self.sleeps.append)
        with self.assertRaises(PromptTooLong):
            b.complete("hello " * 1500, ModelSpec("ollama_chat/llama3.2:latest", 0, 0, num_ctx=512))
        self.assertEqual(self.sleeps, [])

    def test_live_generation_context_exhaustion_raises_prompt_too_long(self):
        b = APIBackend(api_base=os.environ["EVOHARNESS_OLLAMA"], max_tokens=700, temperature=0,
                       sleep=self.sleeps.append)
        with self.assertRaisesRegex(PromptTooLong, "during generation"):
            b.complete("Count from 1 to 400, writing every number. Do not skip any numbers.",
                       ModelSpec("ollama_chat/llama3.2:latest", 0, 0, num_ctx=512))
        self.assertEqual(self.sleeps, [])

    def test_live_small_prompt_succeeds(self):
        b = APIBackend(api_base=os.environ["EVOHARNESS_OLLAMA"], max_tokens=64, sleep=self.sleeps.append)
        out = b.complete("Say hello.", ModelSpec("ollama_chat/llama3.2:latest", 0, 0, num_ctx=4096))
        self.assertTrue(out.text.strip())
        self.assertIsInstance(out.input_tokens, int)
        self.assertIsInstance(out.output_tokens, int)
        self.assertGreater(out.input_tokens, 0)
        self.assertGreater(out.output_tokens, 0)
        self.assertEqual(self.sleeps, [])


def backend_with(api_base=None, **kw):
    mod = SimpleNamespace(completion=Mock())
    if "litellm_api_base" in kw:
        mod.api_base = kw.pop("litellm_api_base")
    with patch.dict(sys.modules, {"litellm": mod}):
        return APIBackend(api_base=api_base, **kw), mod


class Fingerprint(unittest.TestCase):
    M = ModelSpec("ollama_chat/m", 0, 0, num_ctx=4096, think=False)

    def fp(self, model=None, env=None, **kw):
        with patch.dict(os.environ, env or {}, clear=False):
            b, _ = backend_with(**kw)
            return b.fingerprint(model or self.M)

    def test_omitted_and_explicit_default_share_a_fingerprint(self):
        self.assertEqual(self.fp(), self.fp(max_tokens=512))

    def test_equal_num_ctx_sources_share_request_and_fingerprint(self):
        model = ModelSpec("ollama_chat/m", 0, 0, num_ctx=512)
        no_ctx = ModelSpec("ollama_chat/m", 0, 0)
        plain, _ = backend_with()
        extra, _ = backend_with(extra_params={"num_ctx": 512})
        none, _ = backend_with(extra_params={"num_ctx": None})
        for backend, spec in ((extra, model), (extra, no_ctx), (none, model)):
            self.assertEqual(plain._params([], model), backend._params([], spec))
            self.assertEqual(plain.fingerprint(model), backend.fingerprint(spec))

    def test_extra_params_num_ctx_is_ignored_off_ollama_chat(self):
        b, mod = backend_with(max_tokens=700, extra_params={"num_ctx": 512})
        mod.completion.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="partial"), finish_reason="length")],
            usage=SimpleNamespace(prompt_tokens=39, completion_tokens=473))
        for route in ("openai/x", "ollama/x"):
            self.assertEqual(b.complete("hi", ModelSpec(route, 0, 0)).text, "partial")

    def test_each_effective_setting_changes_the_fingerprint(self):
        base = self.fp(api_base="http://a")
        variants = {
            "backend api_base": self.fp(api_base="http://b"),
            "model api_base": self.fp(ModelSpec("ollama_chat/m", 0, 0, "http://c", None, 4096, False), api_base="http://a"),
            "num_ctx": self.fp(ModelSpec("ollama_chat/m", 0, 0, num_ctx=2048, think=False), api_base="http://a"),
            "think": self.fp(ModelSpec("ollama_chat/m", 0, 0, num_ctx=4096, think=True), api_base="http://a"),
            "max_tokens": self.fp(api_base="http://a", max_tokens=99),
            "temperature": self.fp(api_base="http://a", temperature=0.0),
            "extra_params": self.fp(api_base="http://a", extra_params={"top_p": 0.5}),
        }
        for name, v in variants.items():
            with self.subTest(name):
                self.assertNotEqual(v, base)
        self.assertEqual(self.fp(api_base="http://a"), base)

    def test_ignores_price_and_api_key(self):
        a = self.fp(api_base="http://a", api_key="one")
        self.assertEqual(a, self.fp(api_base="http://a", api_key="two"))
        priced = ModelSpec("ollama_chat/m", 9, 9, num_ctx=4096, think=False)
        self.assertEqual(a, self.fp(priced, api_base="http://a"))

    def test_ollama_api_base_env_is_part_of_the_identity(self):
        one = self.fp(env={"OLLAMA_API_BASE": "http://rig-one:11434"})
        two = self.fp(env={"OLLAMA_API_BASE": "http://rig-two:11434"})
        self.assertNotEqual(one, two)

    def test_routing_is_frozen_for_request_and_fingerprint(self):
        with patch.dict(os.environ, {"OLLAMA_API_BASE": "http://rig-one:11434"}):
            b, _ = backend_with()
            before = b.fingerprint(self.M)
            sent = b._params([], self.M)["api_base"]
        with patch.dict(os.environ, {"OLLAMA_API_BASE": "http://rig-two:11434"}):
            self.assertEqual(b.fingerprint(self.M), before)
            self.assertEqual(b._params([], self.M)["api_base"], sent)
        self.assertEqual(sent, "http://rig-one:11434")

    def test_litellm_global_wins_and_is_reflected(self):
        env = {"OLLAMA_API_BASE": "http://env:11434"}
        with patch.dict(os.environ, env):
            plain = self.fp(api_base="http://explicit")
            b, _ = backend_with(api_base="http://explicit", litellm_api_base="http://global:11434")
            self.assertNotEqual(b.fingerprint(self.M), plain)
            self.assertEqual(b._params([], self.M)["api_base"], "http://global:11434")

    def test_defaults_to_localhost_when_nothing_is_set(self):
        with patch.dict(os.environ, {}, clear=True):
            b, _ = backend_with()
            self.assertEqual(b._params([], self.M)["api_base"], "http://localhost:11434")


class CacheIdentity(unittest.TestCase):
    def test_cache_hit_needs_no_credentials(self):
        b, mod = backend_with(api_base="http://a")
        model = ModelSpec("openai/x", 0, 0, api_key_env="TASK20_UNSET_KEY")
        os.environ.pop("TASK20_UNSET_KEY", None)
        cb = CachedBackend(b)
        key = cb.key("p", model, 0, b.fingerprint(model))
        cb._cache[key] = (Response("Answer: 1", 1, 1, 0.0), 0.0, 0.0)
        self.assertEqual(cb.complete("p", model, 0).text, "Answer: 1")
        mod.completion.assert_not_called()
        with self.assertRaisesRegex(ValueError, "TASK20_UNSET_KEY"):
            cb.complete("miss", model, 0)  # a miss still fails at request time

    def test_backend_without_fingerprint_keeps_the_old_key(self):
        old = CachedBackend.key("p", ModelSpec("m", 0, 0, "http://x"), 0)
        import hashlib
        self.assertEqual(old, hashlib.sha256(b"m|http://x|0|p").hexdigest())

    def test_keys_differ_with_fingerprint(self):
        m = ModelSpec("m", 0, 0)
        self.assertNotEqual(CachedBackend.key("p", m, 0, "fp1"), CachedBackend.key("p", m, 0, "fp2"))
        self.assertEqual(CachedBackend.key("p", m, 0, "fp1"), CachedBackend.key("p", m, 0, "fp1"))


class MixedFields(unittest.TestCase):
    FOUR = ["a/one", "b/two", "c/three", "d/judge"]

    def test_round_trip(self):
        entry = {"name": "ollama_chat/x", "num_ctx": 4096, "think": False}
        out = validate_mixed([entry, "ollama_chat/y", "ollama_chat/z", "d/judge"], {})
        self.assertEqual(out[0], entry)

    def test_bad_values_are_rejected(self):
        bad = [{"num_ctx": 0}, {"num_ctx": -1}, {"num_ctx": True}, {"num_ctx": "4096"}, {"num_ctx": 1.5},
               {"think": "no"}, {"think": 1}]
        for extra in bad:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_mixed([{"name": "ollama_chat/x", **extra}, "b/two", "c/three", "d/judge"], {})

    def test_ollama_only_fields_on_other_providers_are_rejected(self):
        for name in ("openai/x", "ollama/x"):
            for extra in ({"num_ctx": 4096}, {"think": False}):
                with self.subTest(name=name, extra=extra), self.assertRaises(ValueError):
                    validate_mixed([{"name": name, **extra}, "b/two", "c/three", "d/judge"], {})

    def test_cli_passes_fields_to_modelspec(self):
        from evoharness.cli import _model_from
        spec = _model_from({"name": "ollama_chat/x", "num_ctx": 4096, "think": False}, ModelSpec("d", 0, 0))
        self.assertEqual((spec.num_ctx, spec.think), (4096, False))

    def test_benchmark_models_file(self):
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "docs" / "benchmark" / "models.mixed.json"
        models = resolve_mixed_models(models_file=str(path), env={})
        self.assertEqual(len(models), 4)
        self.assertEqual(len({m["name"] for m in models}), 4)
        for m in models:
            self.assertTrue(m["name"].startswith("ollama_chat/"))
            self.assertIs(m["think"], False)
            self.assertIn(m["num_ctx"], (2048, 4096, 8192))  # per-model, set by the GPU-fit measurement
