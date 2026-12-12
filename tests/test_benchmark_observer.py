"""Provider-attempt evidence must not change response validation or retries."""
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from evoharness.llm import APIBackend, EmptyResponse, ModelSpec, PromptTooLong, ThinkingExhausted

MODEL = ModelSpec('ollama_chat/fake', 0, 0, num_ctx=4096, think=False)


def reply(text=' Answer: 18 \n', usage=True, finish='stop', reasoning=None, tin=20, tout=5):
    return NS(choices=[NS(message=NS(content=text, reasoning_content=reasoning, tool_calls=None),
                          finish_reason=finish)],
              usage=NS(prompt_tokens=tin, completion_tokens=tout) if usage else None)


def backend(monkeypatch, responses, observer=None):
    completion = Mock(side_effect=responses)
    monkeypatch.setitem(sys.modules, 'litellm', NS(completion=completion, api_base=None))
    sleeps = []
    b = APIBackend(attempt_observer=observer, sleep=sleeps.append, timeout=120, retries=2, retry_backoff=1.0)
    return b, completion, sleeps


def test_observer_success_whitespace_and_thinking(monkeypatch):
    records = []
    b, _, _ = backend(monkeypatch, [reply('<think>private</think> Answer: 18 \n', finish='length')], records.append)
    result = b.complete('task', MODEL, 400)
    assert result.text == ' Answer: 18 \n' == records[0]['reply']
    assert 'private' not in str(records)
    assert records[0]['finish_reason'] == 'length'
    assert records[0]['input_tokens'] == 20
    assert records[0]['attempt_count'] == 1
    assert records[0]['attempt_seconds'] >= 0


@pytest.mark.parametrize('response,exception,attempts,usage', [
    (NS(choices=[]), EmptyResponse, 3, None),
    (NS(choices=[NS(message=None, finish_reason='stop')]), AttributeError, 1, None),
    (reply(reasoning='<think>bad'), EmptyResponse, 3, None),
    (reply(text='<think>outer<think>inner</think>discarded'), EmptyResponse, 3, 20),
    (reply(text=''), EmptyResponse, 3, 20),
    (reply(usage=False), ValueError, 1, None),
    (reply(tout=None), ValueError, 1, 20),
    (reply(text='<think>x</think>', tout=512), ThinkingExhausted, 1, 20),
    (reply(text='', tin=4095, tout=1, finish='length'), PromptTooLong, 1, 4095),
    (TimeoutError('secret diagnostic'), TimeoutError, 3, None),
    (RuntimeError('exceed_context_size_error n_prompt_tokens: 5000 n_ctx: 4096'), PromptTooLong, 1, None),
])
def test_observer_error_paths_unchanged(monkeypatch, response, exception, attempts, usage):
    records = []
    for observer in (None, records.append):
        b, completion, sleeps = backend(monkeypatch, [response] * 3, observer)
        with pytest.raises(exception):
            b.complete('task', MODEL)
        assert completion.call_count == attempts
        assert sleeps == ([1.0, 2.0] if attempts == 3 else [])
    assert len(records) == attempts
    assert all(r['reply'] is None and r['reply_unavailable'] for r in records)
    assert records[0]['input_tokens'] == usage
    assert all(r['attempt_count'] == attempts for r in records)
    assert 'secret diagnostic' not in str(records)


def test_retry_then_success(monkeypatch):
    records = []
    b, _, sleeps = backend(monkeypatch, [TimeoutError(), reply()], records.append)
    b.complete('task', MODEL)
    assert len(records) == 2 and records[0]['error_class'] == 'TimeoutError'
    assert records[1]['error_class'] is None
    assert [r['retry_delay'] for r in records] == sleeps + [0]
    assert all(r['attempt_count'] == 2 for r in records)


def test_observer_failure_is_not_retried(monkeypatch):
    def fail(record):
        raise OSError('log unavailable')
    b, completion, _ = backend(monkeypatch, [reply()], fail)
    with pytest.raises(OSError):
        b.complete('task', MODEL)
    assert completion.call_count == 1


def test_observer_missing_finish_and_content_blocks(monkeypatch):
    records = []
    b, _, _ = backend(monkeypatch, [reply(text=[{'text': ' Answer: 18\n'}], finish=None)], records.append)
    assert b.complete('task', MODEL).text == ' Answer: 18\n'
    assert records[0]['finish_reason'] is None
    assert records[0]['finish_reason_unavailable'] == 'provider omitted finish reason'
