"""LLM backends, response cache, spend budget, and tool-calling support."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelSpec:
    name: str
    price_in: float   # USD per 1M input tokens (you supply this; check provider pricing)
    price_out: float  # USD per 1M output tokens
    api_base: str | None = None
    api_key_env: str | None = None  # environment variable NAME, never the secret
    num_ctx: int | None = None      # Ollama context window; only for ollama_chat/ models
    think: bool | None = None       # Ollama thinking switch; only for ollama_chat/ models


_THINK_TAG = re.compile(r"</?think>", re.IGNORECASE)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> reasoning. Fails closed: anything malformed drops what follows.

    A nested or unterminated <think> keeps only the text before the outer opening tag,
    so nothing after a broken block is ever forwarded. A closing tag with no opening
    tag (the chat template ate it) discards everything before it.
    """
    kept: list[str] = []
    pos, depth = 0, 0
    for m in _THINK_TAG.finditer(text):
        closing = m.group().startswith("</")
        if depth == 0:
            if closing:
                kept, pos = [], m.end()
            else:
                kept.append(text[pos:m.start()])
                depth = 1
        elif closing:
            depth, pos = 0, m.end()
        else:
            return "".join(kept)
    if depth:
        return "".join(kept)
    kept.append(text[pos:])
    return "".join(kept)


@dataclass(frozen=True)
class Response:
    text: str
    input_tokens: int
    output_tokens: int
    cost: float
    tool_calls: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self):
        # The one place every Response is built (backends, cache load, repricing, ReAct): thinking
        # text can never reach the next model, whichever path produced the response.
        object.__setattr__(self, "text", strip_thinking(self.text))


class Backend(Protocol):
    def complete(self, prompt: str, model: ModelSpec, sample: int = 0) -> Response: ...


def price(model: ModelSpec, tin: int, tout: int) -> float:
    return (tin * model.price_in + tout * model.price_out) / 1_000_000


class BudgetExceeded(RuntimeError):
    pass


class EmptyResponse(ValueError):
    """The provider answered, but with no usable text. Often transient on shared/free routers."""


class ThinkingExhausted(ValueError):
    """Thinking used the whole output limit and left no answer. Deterministic, so never retried."""


class PromptTooLong(ValueError):
    """The prompt, or prompt plus generation, does not fit the model's context window. Never retried."""


class CachedBackend:
    """Wraps a backend with a response cache and a recorded-spend cutoff.

    Cache hits are free for the budget but still report their nominal cost, so
    fitness always reflects what a deployed swarm would cost. The key covers the
    model name, endpoint, sample id and prompt; prices are deliberately excluded,
    so correcting a price re-costs cached responses from their token counts
    instead of re-spending on the API.

    Pass ``cache_path`` to persist responses as JSON lines across runs. The
    key also covers the backend's effective request settings (endpoint, temperature,
    max_tokens, context window, thinking switch) when the backend provides a ``fingerprint``.

    One call may overshoot the cutoff before subsequent calls are blocked.
    Safe to share between threads.
    """

    def __init__(self, inner: Backend, budget_usd: float | None = None,
                 cache_path: str | Path | None = None):
        self.inner, self.budget, self.spent = inner, budget_usd, 0.0
        self._cache: dict[str, tuple[Response, float, float]] = {}
        self.hits = self.misses = 0
        self._lock = threading.Lock()
        self._path = Path(cache_path) if cache_path is not None else None
        if self._path is not None:
            self._load()

    @staticmethod
    def key(prompt: str, model: ModelSpec, sample: int, fingerprint: str | None = None) -> str:
        raw = f"{model.name}|{model.api_base if fingerprint is None else fingerprint}|{sample}|{prompt}"
        return hashlib.sha256(raw.encode()).hexdigest()

    def _load(self) -> None:
        if not self._path.is_file():
            return
        with self._path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                    r = Response(
                        e["text"],
                        int(e["input_tokens"]),
                        int(e["output_tokens"]),
                        float(e["cost"]),
                        tool_calls=e.get("tool_calls", []),
                    )
                    self._cache[e["key"]] = (r, float(e["price_in"]), float(e["price_out"]))
                except (ValueError, KeyError, TypeError):
                    continue  # tolerate a truncated or foreign line

    def _persist(self, key: str, r: Response, model: ModelSpec) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = dict(key=key, text=r.text, input_tokens=r.input_tokens, output_tokens=r.output_tokens,
                     cost=r.cost, price_in=model.price_in, price_out=model.price_out,
                     tool_calls=r.tool_calls)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def __len__(self) -> int:
        return len(self._cache)

    def complete(self, prompt: str, model: ModelSpec, sample: int = 0) -> Response:
        fp = self.inner.fingerprint(model) if hasattr(self.inner, "fingerprint") else None
        key = self.key(prompt, model, sample, fp)
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self.hits += 1
                r, pin, pout = hit
                if (pin, pout) != (model.price_in, model.price_out):
                    r = Response(r.text, r.input_tokens, r.output_tokens,
                                 price(model, r.input_tokens, r.output_tokens),
                                 tool_calls=r.tool_calls)
                return r
            if self.budget is not None and self.spent >= self.budget:
                raise BudgetExceeded(f"spent ${self.spent:.4f} >= cap ${self.budget:.4f}")
        r = self.inner.complete(prompt, model, sample)
        with self._lock:
            self.spent += r.cost
            self.misses += 1
            self._cache[key] = (r, model.price_in, model.price_out)
            self._persist(key, r, model)
        return r

    def complete_messages(
        self,
        messages: list[dict[str, Any]],
        model: ModelSpec,
        sample: int = 0,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> Response:
        with self._lock:
            if self.budget is not None and self.spent >= self.budget:
                raise BudgetExceeded(f"spent ${self.spent:.4f} >= cap ${self.budget:.4f}")
        if hasattr(self.inner, "complete_messages"):
            resp = self.inner.complete_messages(
                messages, model, sample, tools=tools, tool_choice=tool_choice
            )
        else:
            prompt = "\n".join(m.get("content", "") for m in messages if m.get("content"))
            resp = self.inner.complete(prompt, model, sample)
        with self._lock:
            self.spent += resp.cost
            self.misses += 1
            if self.budget is not None and self.spent > self.budget:
                raise BudgetExceeded(f"spent ${self.spent:.4f} >= cap ${self.budget:.4f}")
        return resp


_TRANSIENT = {"RateLimitError", "RouterRateLimitError", "Timeout", "APITimeoutError", "APIConnectionError",
              "ServiceUnavailableError", "InternalServerError", "BadGatewayError"}


def is_transient(exc: BaseException) -> bool:
    """Heuristic: provider errors that usually succeed on retry (rate limits, timeouts, 5xx)."""
    if isinstance(exc, (TimeoutError, ConnectionError, EmptyResponse)):
        return True
    if {c.__name__ for c in type(exc).__mro__} & _TRANSIENT:
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and (status in (408, 409, 425, 429) or status >= 500)


def _overflow(model: ModelSpec, exc: BaseException) -> PromptTooLong:
    text = str(exc)
    n = re.search(r"n_prompt_tokens\W+(\d+)", text)
    c = re.search(r"n_ctx\W+(\d+)", text)
    detail = f"{n.group(1) if n else '?'} prompt tokens, context window {c.group(1) if c else '?'}"
    return PromptTooLong(f"{model.name}: prompt does not fit ({detail}); "
                         "raise num_ctx for this model in the models file")


_MAX_TOKENS_UNSET = object()


class APIBackend:
    """Provider-neutral text completions through the optional LiteLLM SDK."""

    def __init__(self, *, api_base: str | None = None, api_key: str | None = None,
                 max_tokens: int | None | object = _MAX_TOKENS_UNSET, temperature: float | None = 0.7,
                 timeout: float = 60.0, extra_params: dict | None = None,
                 retries: int = 2, retry_backoff: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep,
                 attempt_observer: Callable[[dict[str, Any]], None] | None = None):
        try:
            litellm = importlib.import_module("litellm")
        except ModuleNotFoundError as exc:
            if exc.name != "litellm":
                raise
            raise ImportError('APIBackend requires: pip install "evoharness[api]"') from exc
        self._completion = litellm.completion
        if hasattr(litellm, "suppress_debug_info"):
            litellm.suppress_debug_info = True  # drop the "Give Feedback / Get Help" banner on errors
        if retries < 0 or retry_backoff < 0:
            raise ValueError("retries and retry_backoff must be nonnegative")
        self.api_base, self._api_key = api_base, api_key
        self._max_tokens_explicit = max_tokens is not _MAX_TOKENS_UNSET
        self.max_tokens = max_tokens if self._max_tokens_explicit else 512
        self.temperature, self.timeout = temperature, timeout
        self.retries, self.retry_backoff, self._sleep = retries, retry_backoff, sleep
        self.attempt_observer = attempt_observer
        self.extra_params = dict(extra_params or {})
        # Routing is frozen here, once: LiteLLM reads OLLAMA_API_BASE and its api_base global at call
        # time, and the global overrides a per-call api_base. Request and cache fingerprint both use
        # these frozen values. A litellm.api_base global changed after construction is not seen.
        g = getattr(litellm, "api_base", None)
        self._global_api_base = g if isinstance(g, str) and g else None
        self._ollama_env_base = os.environ.get("OLLAMA_API_BASE") or None
        protected = {"model", "messages", "stream", "api_base", "api_key", "timeout", "num_retries"}
        if protected & self.extra_params.keys():
            raise ValueError("extra_params cannot override routing, credentials, messages, "
                             "streaming, timeout, or retries")
        for key in ("num_ctx", "max_tokens", "max_completion_tokens", "num_predict"):
            value = self.extra_params.get(key)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
                raise ValueError(f"extra_params {key} must be None or a positive integer")
        limits = [self.extra_params.get(k) for k in ("max_tokens", "max_completion_tokens")]
        if self._max_tokens_explicit:
            limits.append(self.max_tokens)
        if len({v for v in limits if isinstance(v, int) and not isinstance(v, bool)}) > 1:
            raise ValueError("conflicting explicit output limits")

    def _api_base(self, model: ModelSpec) -> str | None:
        """The endpoint LiteLLM will actually use, from frozen inputs only."""
        if self._global_api_base:
            return self._global_api_base
        if model.api_base is not None:
            return model.api_base
        if self.api_base is not None:
            return self.api_base
        if model.name.startswith("ollama_chat/"):
            return self._ollama_env_base or "http://localhost:11434"
        return None

    def _settings(
        self,
        model: ModelSpec,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> dict:
        """Everything about the request except messages and credentials (no environment lookup for keys)."""
        params = dict(self.extra_params)
        params.update(model=model.name, stream=False, timeout=self.timeout, num_retries=0)
        if tools:
            params["tools"] = tools
            if tool_choice:
                params["tool_choice"] = tool_choice
        if self.max_tokens is not None and (self._max_tokens_explicit or not
                {"max_tokens", "max_completion_tokens", "num_predict"} & params.keys()):
            params["max_tokens"] = self.max_tokens
        # num_predict is an output alias only on Ollama; the route is not known in __init__.
        if model.name.startswith(("ollama/", "ollama_chat/")) and params.get("num_predict") is not None:
            for key in ("max_tokens", "max_completion_tokens"):
                if params.get(key) is not None and params[key] != params["num_predict"]:
                    raise ValueError("conflicting explicit output limits")
        if self.temperature is not None:
            params.setdefault("temperature", self.temperature)
        api_base = self._api_base(model)
        if api_base is not None:
            params["api_base"] = api_base
        if model.name.startswith("ollama_chat/"):
            if model.think is not None:
                params["think"] = model.think
            if model.num_ctx is not None:
                if params.get("num_ctx") is not None and params["num_ctx"] != model.num_ctx:
                    raise ValueError("conflicting explicit num_ctx values")
                params["num_ctx"] = model.num_ctx
            # Fail loud instead of silently trimming the prompt or evicting its start mid-generation.
            params["extra_body"] = {**(params.get("extra_body") or {}), "truncate": False, "shift": False}
        return params

    def _credentials(self, model: ModelSpec) -> str | None:
        if model.api_key_env is not None:
            api_key = os.environ.get(model.api_key_env)
            if not api_key:
                raise ValueError(f"missing credential environment variable: {model.api_key_env}")
            return api_key
        if model.api_base is not None and model.api_base != self.api_base:
            return None
        return self._api_key

    def _params(
        self,
        messages: list[dict[str, Any]],
        model: ModelSpec,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> dict:
        params = self._settings(model, tools=tools, tool_choice=tool_choice)
        params["messages"] = messages
        api_key = self._credentials(model)
        if api_key is not None:
            params["api_key"] = api_key
        return params

    def fingerprint(self, model: ModelSpec) -> str:
        """Hash of the effective request settings (no messages, no credentials, no price), for cache keys."""
        settings = self._settings(model)
        for k in ("timeout", "num_retries", "stream"):
            settings.pop(k, None)
        return hashlib.sha256(json.dumps({"policy": 2, "settings": settings},
                                         sort_keys=True, default=str).encode()).hexdigest()

    @staticmethod
    def _output_limit(params: dict) -> int | None:
        for k in ("max_tokens", "max_completion_tokens", "num_predict"):
            if k == "num_predict" and not params.get("model", "").startswith(("ollama/", "ollama_chat/")):
                continue
            v = params.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        return None

    def _once(self, params: dict, model: ModelSpec, observed: dict | None = None) -> Response:
        result = self._completion(**params)
        if not getattr(result, "choices", None):
            raise EmptyResponse("model API returned no completion choices")
        choice = result.choices[0]
        if observed is not None:
            observed["finish_reason"] = getattr(choice, "finish_reason", None)
            observed["finish_reason_unavailable"] = (
                None if observed["finish_reason"] is not None else "provider omitted finish reason")
        msg = choice.message
        reasoning = getattr(msg, "reasoning_content", None)
        if isinstance(reasoning, str) and _THINK_TAG.search(reasoning):
            raise EmptyResponse("model API returned malformed thinking; reply discarded")
        content = msg.content
        if isinstance(content, list):
            content = "".join(block.get("text", "") for block in content if isinstance(block, dict))
        raw = content if isinstance(content, str) else ""
        thought = (bool(re.search(r"<think>", raw, re.IGNORECASE))
                   or (isinstance(reasoning, str) and bool(reasoning.strip())))
        resp = Response(raw, 0, 0, 0.0)  # strips thinking; reasoning_content is never read into output
        text = resp.text

        tool_calls: list[dict[str, Any]] = []
        raw_tc = getattr(msg, "tool_calls", None)
        if raw_tc:
            for tc in raw_tc:
                fn = getattr(tc, "function", None)
                fn_name = getattr(fn, "name", "") if fn else ""
                fn_args = getattr(fn, "arguments", "{}") if fn else "{}"
                tc_id = getattr(tc, "id", "") or f"call_{len(tool_calls)}"
                tool_calls.append({
                    "id": tc_id,
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "arguments": fn_args,
                    },
                })

        usage = getattr(result, "usage", None)
        tin, tout = getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)
        if observed is not None:
            for key, value in (("input_tokens", tin), ("output_tokens", tout)):
                valid = isinstance(value, int) and value >= 0
                observed[key] = value if valid else None
                observed[key + "_unavailable"] = None if valid else "provider omitted valid token usage"
        usable = isinstance(tin, int) and isinstance(tout, int) and tin >= 0 and tout >= 0
        empty = not text.strip() and not tool_calls
        limit = self._output_limit(params)
        num_ctx = model.num_ctx
        if num_ctx is None and model.name.startswith("ollama_chat/"):
            num_ctx = params.get("num_ctx")
        # Deterministic failures first: they must not be mistaken for the transient empty reply.
        if (usable and num_ctx is not None and tin + tout >= num_ctx
                and (limit is None or tout < limit)
                and (getattr(choice, "finish_reason", None) == "length" or empty)):
            raise PromptTooLong(f"{model.name}: context window full during generation ({tin} prompt + {tout} "
                                f"output tokens, num_ctx {num_ctx}); raise num_ctx for this model "
                                "in the models file")
        if empty:
            if thought and usable and limit is not None and tout >= limit:
                raise ThinkingExhausted("thinking used the whole output limit: raise max_tokens or set think:false")
            raise EmptyResponse("model API returned no text or tool calls; choose a text-capable model "
                                "or increase its output limit")
        if not usable:
            raise ValueError("model API omitted valid token usage; cannot report inference cost")
        return Response(text, tin, tout, price(model, tin, tout), tool_calls=tool_calls)

    def _observed(self, params: dict, model: ModelSpec, sample: int) -> Response:
        """Buffer metadata until the logical call ends; never retain rejected content.

        Observer exceptions propagate outside the retry boundary. The default path below
        remains unchanged. Per-call state is local, including for concurrent callers.
        Diagnostics deliberately omit provider exception text, which may contain secrets.
        """
        started, records = time.monotonic(), []
        fingerprint = self.fingerprint(model)
        prompt_id = hashlib.sha256(json.dumps(params["messages"], sort_keys=True).encode()).hexdigest()
        try:
            for attempt in range(self.retries + 1):
                rec = dict(model=model.name, sample=sample, fingerprint=fingerprint, prompt_id=prompt_id,
                           attempt=attempt + 1, reply=None, reply_unavailable="no accepted response",
                           error_class=None, diagnostic=None, retry_delay=0.0, retry_wait_seconds=0.0)
                for key in ("input_tokens", "output_tokens", "finish_reason"):
                    rec[key], rec[key + "_unavailable"] = None, "validation boundary not reached"
                tick = time.monotonic()
                try:
                    response = self._once(params, model, rec)
                except Exception as exc:
                    rec["attempt_seconds"] = time.monotonic() - tick
                    overflow = "exceed_context_size_error" in str(exc)
                    rec["error_class"] = "PromptTooLong" if overflow else type(exc).__name__
                    rec["diagnostic"] = "provider attempt rejected: " + rec["error_class"]
                    retry = (attempt < self.retries and not overflow
                             and not isinstance(exc, (PromptTooLong, ThinkingExhausted)) and is_transient(exc))
                    rec["retry_delay"] = self.retry_backoff * 2 ** attempt if retry else 0.0
                    records.append(rec)
                    if overflow and not isinstance(exc, (PromptTooLong, ThinkingExhausted)):
                        raise _overflow(model, exc) from exc
                    if not retry:
                        raise
                    waiting = time.monotonic()
                    self._sleep(rec["retry_delay"])
                    rec["retry_wait_seconds"] = time.monotonic() - waiting
                else:
                    rec.update(attempt_seconds=time.monotonic() - tick, reply=response.text, reply_unavailable=None)
                    records.append(rec)
                    return response
        finally:
            elapsed = time.monotonic() - started
            for rec in records:
                rec.update(attempt_count=len(records), logical_seconds=elapsed)
                self.attempt_observer(rec)

    def complete_messages(
        self,
        messages: list[dict[str, Any]],
        model: ModelSpec,
        sample: int = 0,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> Response:
        params = self._params(messages, model, tools=tools, tool_choice=tool_choice)
        if self.attempt_observer is not None:
            return self._observed(params, model, sample)
        attempt = 0
        while True:
            try:
                return self._once(params, model)
            except (PromptTooLong, ThinkingExhausted):
                raise
            except Exception as exc:
                if "exceed_context_size_error" in str(exc):  # before is_transient: some litellm versions say 500
                    raise _overflow(model, exc) from exc
                if attempt >= self.retries or not is_transient(exc):
                    raise
                self._sleep(self.retry_backoff * (2 ** attempt))
                attempt += 1

    def complete(self, prompt: str, model: ModelSpec, sample: int = 0) -> Response:
        return self.complete_messages([{"role": "user", "content": prompt}], model, sample)


class MockBackend:
    """Deterministic offline backend for tests and demos. NOT a model of real LLM behavior."""

    def __init__(self, answers: dict[str, str], base: list[float], input_bonus: float = 0.06,
                 model_names: list[str] | None = None):
        if not base:
            raise ValueError("base must list at least one probability")
        self.answers, self.base, self.bonus = answers, base, input_bonus
        self.models: list[str] = list(model_names or [])
        self._lock = threading.Lock()

    def complete(self, prompt: str, model: ModelSpec, sample: int = 0) -> Response:
        with self._lock:
            if model.name not in self.models:
                self.models.append(model.name)
            idx = self.models.index(model.name)
        ref = next((a for q, a in self.answers.items() if f"Task: {q}\n" in prompt), "?")
        n_in = min(prompt.count("[input from agent"), 3)
        p = min(0.98, self.base[idx % len(self.base)] + self.bonus * n_in)
        h = int(hashlib.sha256(f"{prompt}|{model.name}|{sample}".encode()).hexdigest(), 16)
        ok = (h % 10_000) / 10_000 < p
        text = f"Answer: {ref if ok else 'wrong'}"
        tin, tout = len(prompt) // 4, len(text) // 4 + 1
        return Response(text, tin, tout, price(model, tin, tout))

    def complete_messages(
        self,
        messages: list[dict[str, Any]],
        model: ModelSpec,
        sample: int = 0,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> Response:
        prompt = "\n".join(m.get("content", "") for m in messages if m.get("content"))
        return self.complete(prompt, model, sample)
