"""Offline runner acceptance tests: eight tasks, real presets/executor/voting."""
import json
import os
from dataclasses import replace

import pytest
from benchmarks import run

from evoharness.executor import Task, exact_match, run_genome
from evoharness.llm import EmptyResponse, ModelSpec, PromptTooLong, Response, ThinkingExhausted


class Recording:
    def __init__(self, answers=None, failure=None):
        self.calls = []
        self.answers = answers or ['$18', '7', '18.0', '7', '18']
        self.failure = failure

    def fingerprint(self, model):
        return 'fingerprint:' + model.name + str(model.num_ctx)

    def complete(self, prompt, model, sample=0):
        self.calls.append((prompt, model, sample))
        if self.failure:
            self.failure(prompt, model, sample)
        return Response('Answer: ' + self.answers[(sample - 100) % 5] if 100 <= sample < 105
                        else 'Answer: 18', 20, 5, 0)


@pytest.fixture(autouse=True)
def no_disk_sync(monkeypatch):
    # Durability is pinned by the one test that counts fsync calls; everywhere else it only costs time.
    monkeypatch.setattr(run.os, 'fsync', lambda fd: None)


@pytest.fixture
def roster():
    return [ModelSpec(f'ollama_chat/model{i}', 0, 0, num_ctx=4096, think=False) for i in range(4)]


@pytest.fixture
def tasks():
    return [{'id': f'q{i}', 'split': 'search' if i < 4 else 'select',
             'prompt': f'question {i}', 'reference': '18'} for i in range(8)]


def runner(tmp_path, roster, tasks, backend=None, **kwargs):
    return run.Runner(tmp_path, tasks, roster, backend or Recording(), namespace='fake', **kwargs)


def test_numeric_guard_and_assignments(roster, tasks):
    with pytest.raises(ValueError, match='numeric_match'):
        run.evaluator([Task('q', '18')], Recording(), roster, ['solo'], scorer=exact_match)
    for arm in ('A', 'C', 'D', 'E'):
        g, roles, models = run.arm_spec(arm, roster, 2)
        assert [models[m] for m in g.models] == (roster if arm == 'E' else [roster[2]] * g.n)
        if arm == 'A':
            assert roles == run.PRESETS['solo']['roles']


@pytest.mark.parametrize('answers,b3,b5', [
    (['$18', '7', '18.0', '7', '18'], '$18', '$18'),
    (['18', '7', '9', '7', '18'], '18', '18'),
    (['7', '18', '9', '18', '7'], '7', '7'),
])
def test_real_runner_numeric_votes_and_ties(tmp_path, roster, tasks, answers, b3, b5):
    r = runner(tmp_path, roster, tasks, Recording(answers))
    rows = r.votes(0)
    assert all(x['answer'] == b3 for x in rows['B3'])
    assert all(x['answer'] == b5 for x in rows['B5'])
    assert len(r.raw.calls) == 40
    assert r.summaries['B3']['logical_calls'] == 24
    assert r.summaries['B5']['logical_calls'] == 40
    assert len(set(r.summaries['B3']['call_ids']) | set(r.summaries['B5']['call_ids'])) == 40


def test_all_arms_replay_and_sample_isolation(tmp_path, roster, tasks):
    r = runner(tmp_path, roster, tasks)
    rows = r.execute(['A', 'B3', 'B5', 'C', 'D', 'E'], 0)
    assert set(rows) == {'A', 'B3', 'B5', 'C', 'D', 'E'}
    assert all(len(v) == 8 for v in rows.values())
    assert set(s for _, _, s in r.raw.calls) == {0, 100, 101, 102, 103, 104, 200, 300, 400}
    replay = runner(tmp_path, roster, tasks)
    assert replay.execute(list(rows), 0) == rows
    assert replay.raw.calls == []


def test_mixed_node_cache_without_response_cache_and_fresh_process(tmp_path, roster, tasks):
    r = runner(tmp_path, roster, tasks, response_cache=False)
    rows = r.mixed()
    assert len(r.raw.calls) == 32
    assert r.summaries['E']['node_cache_hits'] == 24
    g, roles, models = run.arm_spec('E', roster, 0)
    direct = Recording()
    expected = [run_genome(g, Task(t['prompt'], t['reference']), direct, models, roles, 400).answer for t in tasks]
    assert [x['answer'] for x in rows] == expected
    assert [p for p, m, s in r.raw.calls if m == roster[3]] == [
        p for p, m, s in direct.calls if m == roster[3]]
    # Remove only completed assembly rows to prove persisted pre-runs rebuild node_cache.
    records = [x for x in run.read_jsonl(r.outcomes_path) if x.get('arm') != 'E']
    r.outcomes_path.write_text(''.join(json.dumps(x) + '\n' for x in records))
    records = [x for x in run.read_jsonl(r.record_path) if x['node'] != 3]
    r.record_path.write_text(''.join(json.dumps(x) + '\n' for x in records))
    replay = runner(tmp_path, roster, tasks, response_cache=False)
    replay.mixed()
    assert len(replay.raw.calls) == 8
    assert replay.summaries['E']['node_cache_hits'] == 24
    assert all(m == roster[3] for _, m, _ in replay.raw.calls)
    final = runner(tmp_path, roster, tasks, response_cache=False)
    final.mixed()
    assert final.raw.calls == []


@pytest.mark.parametrize('error', [PromptTooLong, ThinkingExhausted, EmptyResponse, TimeoutError, ValueError])
@pytest.mark.parametrize('arm', ['B3', 'C', 'D', 'E'])
def test_failures_retained_and_disk_resume(tmp_path, roster, tasks, error, arm):
    def fail(*args):
        raise error('injected')
    r = runner(tmp_path, roster, tasks, Recording(failure=fail))
    rows = r.execute([arm], 0)[arm]
    assert len(rows) == 8 and all(x['score'] == 0 for x in rows)
    assert r.summaries[arm]['agent_error_questions'] == 8
    assert r.summaries[arm]['errors'][run.error_type(error())] == 8
    if arm == 'E':
        assert len(r.raw.calls) == 8 and all(m == roster[0] for _, m, _ in r.raw.calls)
    replay = runner(tmp_path, roster, tasks)
    assert replay.execute([arm], 0)[arm] == rows
    assert replay.raw.calls == []


@pytest.mark.parametrize('sample,b3', [(102, 0), (103, 1)])
def test_vote_failure_membership(tmp_path, roster, tasks, sample, b3):
    def fail(prompt, model, s):
        if s == sample:
            raise TimeoutError()
    r = runner(tmp_path, roster, tasks, Recording(failure=fail))
    rows = r.votes(0)
    assert all(x['score'] == b3 for x in rows['B3'])
    assert all(x['score'] == 0 for x in rows['B5'])
    replay = runner(tmp_path, roster, tasks)
    assert replay.votes(0) == rows
    assert replay.raw.calls == []


@pytest.mark.parametrize('scores,errors,base,best', [
    ([45, 40, 30, 20], [0]*4, 0, 0),
    ([46, 45, 30, 20], [0]*4, 1, 0),
    ([49, 48, 46, 45], [0]*4, 3, 0),
    ([40]*4, [2, 1, 1, 3], 1, 1),
    ([40]*4, [0]*4, 0, 0),
])
def test_ranking_headroom_ties(scores, errors, base, best):
    d = run.rank_models(scores, errors)
    assert (d['base'], d['best']) == (base, best)
    assert d['a_best'] == (best != base)
    assert d['tie_occurred'] == (len(set(scores)) < 4)


def test_all_above_headroom_stops():
    with pytest.raises(ValueError, match='Ryan'):
        run.rank_models([46]*4, [0]*4)


def test_feasibility_order_and_reference_time():
    d = run.feasibility({'A': 1000, 'B3': 1000, 'B5': 8000, 'C': 1000, 'D': 1000, 'E': 1000})
    assert [x['test_count'] for x in d['projections']] == [200, 200]
    assert d['vote_arm'] == 'B3'
    d = run.feasibility(dict.fromkeys(['A', 'B3', 'B5', 'C', 'D', 'E', 'A-best'], 2500))
    assert [x['test_count'] for x in d['projections']] == [200, 200, 150]
    assert d['stop_for_owner']


def test_timing_event_order(tmp_path, roster, tasks):
    events = []
    clock_value = iter(range(10000))
    def clock():
        events.append('clock')
        return next(clock_value)
    r = runner(tmp_path, roster, tasks, clock=clock, stage=lambda m: events.append('load' if m else 'unload'),
               event=lambda e: events.append(e))
    r.mixed()
    assert events.index('timer_start') < events.index('load')
    assert max(i for i, e in enumerate(events) if e == 'save') < events.index('timer_stop')
    assert events.count('load') == 4


def test_local_gate_and_test_refusal(tmp_path, roster):
    for env in ({'OPENAI_API_KEY': 'dummy'}, {'AWS_SECRET_ACCESS_KEY': 'dummy'}, {'HF_TOKEN': 'dummy'}):
        with pytest.raises(ValueError, match='credential'):
            run.local_only(roster, Recording(), env=env, cwd=tmp_path)
    (tmp_path / '.env').touch()
    with pytest.raises(ValueError, match='dotenv'):
        run.local_only(roster, Recording(), env={}, cwd=tmp_path)
    (tmp_path / '.env').unlink()
    for bad in (replace(roster[0], name='openai/fake'), replace(roster[0], price_in=1),
                replace(roster[0], api_base='http://remote:11434'),
                replace(roster[0], api_base='http://user:pass@localhost:11434')):
        with pytest.raises(ValueError):
            run.local_only([bad], Recording(), env={}, cwd=tmp_path)
    with pytest.raises(ValueError, match='INVOCATION_ID'):
        run.admission('test', False, run.SimpleNamespace(env={}))


@pytest.mark.parametrize('models', [[], [{'name': 'fake', 'size': 100, 'size_vram': 99, 'context_length': 4096}],
                                    [{'name': 'fake', 'size': 100, 'size_vram': 100}]])
def test_gpu_missing_partial_ambiguous(models):
    with pytest.raises(ValueError, match='GPU'):
        run.check_residency({'models': models}, 'fake', 4096)


def test_namespace_uses_existing_fingerprint(monkeypatch, roster):
    import sys
    from types import SimpleNamespace

    from evoharness.llm import APIBackend
    monkeypatch.setitem(sys.modules, 'litellm', SimpleNamespace(completion=lambda **kw: None, api_base=None))
    backend = APIBackend(api_base='http://localhost:11434', **run.RETRY)
    code = dict(source_tree='tree', runner_blob='blob', harness_commit='commit')
    digests = ['a' * 64] * 4
    def ns(ms=roster, ds=digests, cd=code, b=backend):
        return run.namespace(ms, ds, b, cd, {'source': 'fake'})[0]
    first = ns()
    assert ns(cd={**code, 'harness_commit': 'docs-only-commit'}) == first
    assert ns(cd={**code, 'supervisor_blob': 'new'}) == first
    assert ns(cd={**code, 'source_tree': 'new'}) != first
    assert ns(cd={**code, 'runner_blob': 'new'}) != first
    assert ns(ds=['b'*64, *digests[1:]]) != first
    for replacement in (replace(roster[0], num_ctx=2048), replace(roster[0], think=True),
                        replace(roster[0], api_base='http://127.0.0.1:11434')):
        assert ns(ms=[replacement, *roster[1:]]) != first
    for setting in (dict(temperature=0.2), dict(max_tokens=1024), dict(api_base='http://127.0.0.1:11434')):
        assert ns(b=APIBackend(**setting)) != first
    for setting in (dict(timeout=60), dict(retries=1), dict(retry_backoff=2)):
        assert ns(b=APIBackend(**{**run.RETRY, **setting})) != first
    assert backend.fingerprint(roster[0]) == backend.fingerprint(replace(roster[0], price_in=99,
                                                                                        api_key_env='DUMMY_KEY'))
    assert backend.fingerprint(roster[0]) == APIBackend().fingerprint(roster[0])


def test_cache_identity_miss_on_original_node_sample_role_and_model(roster, tasks):
    g, roles, models = run.arm_spec('E', roster, 0)
    cache, b = {}, Recording()
    task = Task(tasks[0]['prompt'], '18')
    run_genome(run.solver_prefix(g, 1), task, b, models, roles, 400, node_cache=cache)
    assert len(b.calls) == 1
    run_genome(run.solver_prefix(g, 1), task, b, models, roles, 400, node_cache=cache)
    assert len(b.calls) == 1
    run_genome(run.Genome([1], [1], set()), task, b, models, roles, 400, node_cache=cache)
    run_genome(run.solver_prefix(g, 1), task, b, models, roles, 401, node_cache=cache)
    changed_roles = [*roles]
    changed_roles[1] += ' changed'
    run_genome(run.solver_prefix(g, 1), task, b, models, changed_roles, 400, node_cache=cache)
    changed_models = [*models]
    changed_models[1] = replace(models[1], num_ctx=2048)
    run_genome(run.solver_prefix(g, 1), task, b, changed_models, roles, 400, node_cache=cache)
    assert len(b.calls) == 5


def test_sampling_deterministic_and_fake_task_file(tmp_path, capsys):
    from benchmarks.gsm8k.sample import sample
    source = '\n'.join(json.dumps({'question': f'q{i}', 'answer': f'work #### {i * 10000}'})
                       for i in range(300)).encode()
    rows, metadata = sample(source, tmp_path / 'one')
    other, _ = sample(source, tmp_path / 'two')
    assert rows == other and len(rows) == 250
    assert [r['split'] for r in rows] == ['search']*30 + ['select']*20 + ['test']*200
    assert len(run.load_tasks(tmp_path / 'one/tasks.jsonl')) == 50
    assert len(run.load_tasks(tmp_path / 'one/tasks.jsonl', 5)) == 5
    assert 'source_sha256' in metadata and '>= 1e6' in capsys.readouterr().out
    assert metadata['reference_summary_split'] == 'dev'
    assert metadata['max_reference'] == max(int(t['reference']) for t in rows[:50])
    assert all('work' not in r['reference'] for r in rows)
    with pytest.raises(ValueError, match='frozen'):
        sample(source, tmp_path / 'one')


def test_attempt_accounting_log_failure_and_fresh_vote_prefix(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, provider, sleeps = backend(monkeypatch, [TimeoutError(), reply()] + [reply()] * 100)
    r = runner(tmp_path, roster, tasks, raw)
    r.votes(0)
    assert r.summaries['B5']['fresh']
    assert r.summaries['B3']['logical_calls'] == 24
    assert r.summaries['B3']['provider_attempts'] == 25
    assert r.summaries['B5']['provider_attempts'] == 41
    assert sum(a['attempt_seconds'] for a in r.attempts) == r.summaries['B5']['provider_seconds']
    assert sleeps == [1.0]
    again = runner(tmp_path, roster, tasks, raw)
    again.votes(0)
    assert provider.call_count == 41 and not again.summaries['B5']['fresh']
    assert again.summaries['B5']['new_provider_attempts'] == 0
    bad = runner(tmp_path / 'bad', roster, tasks, raw)
    bad.log_path.mkdir()
    with pytest.raises(run.EvidenceError):
        bad.graph_arm('C', 0)


def test_attempt_terminal_timeout_retains_durations(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend
    raw, provider, _ = backend(monkeypatch, [TimeoutError()] * 24)
    r = runner(tmp_path, roster, tasks, raw)
    r.graph_arm('A', 0)
    assert provider.call_count == 24
    assert r.summaries['A']['provider_attempts'] == 24
    assert r.summaries['A']['agent_error_questions'] == 8
    assert r.summaries['A']['unavailable_usage'] == 24
    assert all(a['attempt_seconds'] >= 0 for a in r.attempts)


def test_matching_decision_and_fit_margin(tmp_path, roster, tasks):
    decision = tmp_path / 'dev-decision.json'
    decision.write_text('{}')
    with pytest.raises(ValueError, match='incomplete'):
        run.matching_decision(decision, 'namespace')
    r = runner(tmp_path, roster, tasks)
    r.attempts = [dict(model=roster[0].name, error_class=None, reply='ok', input_tokens=3328)]
    assert run.validate_fit(r, 512)
    r.attempts[0]['input_tokens'] += 1
    assert not run.validate_fit(r, 512)


def test_holm_and_report_comparators(tmp_path, roster, tasks):
    def scores(value):
        return [dict(question=f'q{i}', score=value) for i in range(8)]
    rows = {'A': scores(0), 'A-best': scores(1), 'B3': scores(1), 'C': scores(0), 'D': scores(0), 'E': scores(1)}
    family, exploratory = run.comparisons(rows, a_best=True)
    assert next(c for c in family if c['arm'] == 'E')['comparator'] == 'A-best'
    assert not next(c for c in family if c['arm'] == 'E')['supports_improvement']
    assert next(c for c in family if c['arm'] == 'B3')['supports_improvement']
    assert all(c['comparator'] == 'B3' for c in exploratory)
    r = runner(tmp_path, roster, tasks)
    actual = r.execute(['A', 'B3', 'C', 'D', 'E'], 0)
    run.report(tmp_path, actual, r.summaries, {'command': 'offline'})
    report = (tmp_path / 'RESULTS.md').read_text()
    assert 'numeric_match' == json.loads((tmp_path / 'results.json').read_text())['scorer']
    assert 'no difference shown' in report and 'Holm' in report


def test_effective_endpoint_and_explicit_settings(monkeypatch, tmp_path, roster):
    from test_benchmark_observer import backend
    b, _, _ = backend(monkeypatch, [])
    assert b.timeout == 120 and b.retries == 2 and b.retry_backoff == 1.0
    for m in roster:
        settings = b._settings(m)
        assert settings['max_tokens'] == 512 and settings['temperature'] == 0.7
        assert settings['num_ctx'] == 4096 and settings['think'] is False
    b._global_api_base = 'https://example.invalid'
    with pytest.raises(ValueError, match='effective endpoint'):
        run.local_only(roster, b, env={}, cwd=tmp_path)


def test_gpu_only_intended_model_and_stage_unload(monkeypatch, roster):
    events = []
    m = roster[0]
    loaded = [dict(name='previous')]
    def api(path, body=None, **kwargs):
        if path == '/api/ps':
            return dict(models=loaded[:])
        events.append(body)
        if body.get('keep_alive') == 0:
            loaded.clear()
        else:
            loaded.append(dict(name='model0', size=100, size_vram=100, context_length=4096))
        return {}
    monkeypatch.setattr(run, 'ollama', api)
    run.live_stage(m)
    assert events[0] == {'model': 'previous', 'keep_alive': 0}
    assert events[1]['options']['num_ctx'] == 4096
    with pytest.raises(ValueError):
        run.check_residency({'models': loaded * 2}, 'model0', 4096)


def test_fresh_process_rebuilds_node_cache(tmp_path, roster, tasks):
    import os
    import subprocess
    import sys
    from dataclasses import asdict
    r = runner(tmp_path, roster, tasks, response_cache=False)
    r.mixed()
    r.outcomes_path.write_text('')
    fixture = tmp_path / 'fixture.json'
    fixture.write_text(json.dumps(dict(tasks=tasks, models=[asdict(m) for m in roster])))
    script = '''
import json, sys
from pathlib import Path
from test_benchmark import Recording
from benchmarks.run import Runner
from evoharness.llm import ModelSpec
path = Path(sys.argv[1])
f = json.loads((path / 'fixture.json').read_text())
b = Recording()
r = Runner(path, f['tasks'], [ModelSpec(**m) for m in f['models']], b,
           namespace='fake', response_cache=False)
r.mixed()
assert r.summaries['E']['node_cache_hits'] == 24
assert len(b.calls) == 0
'''
    env = dict(os.environ, PYTHONPATH=str(run.ROOT / 'tests') + os.pathsep + str(run.ROOT))
    subprocess.run([sys.executable, '-c', script, str(tmp_path)], check=True, env=env, cwd=run.ROOT)


@pytest.mark.parametrize('profile', ['normal', 'smaller_context', 'raise_output_limit', 'base_context',
                                     'configured_context', 'thinking_limit', 'headroom'])
def test_offline_cli_calibration_selection_timing(monkeypatch, tmp_path, roster, profile):
    import hashlib
    import sys
    from dataclasses import asdict
    from types import SimpleNamespace

    from test_benchmark_observer import reply
    if profile == 'configured_context':
        roster = [replace(m, num_ctx=2048) for m in roster]
    tasks = [dict(id=f'q{i}', prompt=f'q{i}', reference='18',
                  split='search' if i < 30 else 'select' if i < 50 else 'test') for i in range(250)]
    taskfile = tmp_path / 'tasks.jsonl'
    taskfile.write_text(''.join(json.dumps(t) + '\n' for t in tasks))
    (tmp_path / 'dataset.json').write_text(json.dumps(dict(source_sha256='a'*64,
                                          tasks_sha256=hashlib.sha256(taskfile.read_bytes()).hexdigest())))
    modelsfile = tmp_path / 'models.json'
    modelsfile.write_text(json.dumps({'mixed': [asdict(m) for m in roster]}))
    def completion(**kwargs):
        prompt = kwargs['messages'][0]['content']
        question = prompt.split('Task: q')[1].split('\n')[0]
        limit = profile in ('raise_output_limit', 'thinking_limit') and kwargs['max_tokens'] == 512
        tin = 3400 if (profile == 'base_context' and kwargs['model'] == roster[0].name
                       and '[input from agent' in prompt) else 20
        correct = 48 if profile == 'headroom' and kwargs['model'] == roster[0].name else 40
        text = 'Answer: 18' if int(question) < correct else 'Answer: 0'
        if profile == 'thinking_limit' and limit:
            text = '<think>discarded</think>'
        return reply(text,
                     finish='length' if limit else 'stop', tin=tin, tout=512 if limit else 5)
    monkeypatch.setitem(sys.modules, 'litellm', SimpleNamespace(completion=completion, api_base=None))
    code = dict(source_tree='tree', runner_blob='blob', supervisor_blob='gate', harness_commit='commit')
    monkeypatch.setattr(run, 'code_identity', lambda: code)
    gate = run.local_only
    monkeypatch.setattr(run, 'local_only', lambda models, backend, **kw:
                        gate(models, backend, env={}, cwd=tmp_path))
    loaded = []
    def api(path, payload=None, **kwargs):
        if path == '/api/tags':
            return {'models': [dict(name=m.name.split('/', 1)[1], digest=str(i)*64) for i, m in enumerate(roster)]}
        if path == '/api/ps':
            return {'models': loaded[:]}
        loaded.clear()
        if payload['keep_alive'] != 0:
            offload = (profile == 'smaller_context' and payload['model'] == 'model2'
                       and payload['options']['num_ctx'] == 4096)
            loaded.append(dict(name=payload['model'], context_length=payload['options']['num_ctx'],
                               size=100, size_vram=50 if offload else 100))
        return {}
    monkeypatch.setattr(run, 'ollama', api)
    common = ['--tasks', str(taskfile), '--models-file', str(modelsfile), '--output', str(tmp_path),
              '--attended-services-stopped']
    for phase in ('calibrate', 'select', 'time'):
        if phase == 'select' and profile == 'base_context':
            assert run.main([*common, '--phase', phase]) == 1
            invalid = json.loads((tmp_path / 'dev-decision.json').read_text())
            assert not invalid['complete'] and 'context changed' in invalid['invalid']
        assert run.main([*common, '--phase', phase]) == 0
    decision = json.loads((tmp_path / 'dev-decision.json').read_text())
    assert decision['complete'] and decision['cache_passed'] and decision['gpu_passed']
    assert decision['selection']['scores'] == ([48, 40, 40, 40] if profile == 'headroom' else [40]*4)
    if profile == 'headroom':
        assert decision['selection']['base'] == 1 and decision['selection']['a_best']
        assert decision['timing']['A-best']['correct'] == 48
    assert decision['timing']['B5']['provider_attempts'] == 250
    assert decision['timing']['E']['provider_attempts'] == 200
    assert decision['timing']['E']['node_cache_hits'] == 150
    assert decision['timing']['B3']['fresh'] and decision['timing']['B5']['fresh']
    measured_report = json.loads((tmp_path / 'results.json').read_text())
    assert measured_report['experiment_totals']['provider_attempts'] == 1050
    calibration = json.loads((tmp_path / 'calibration.json').read_text())
    assert calibration['max_tokens'] == (1024 if profile in ('raise_output_limit', 'thinking_limit') else 512)
    assert calibration['models'][2]['num_ctx'] == (
        2048 if profile in ('smaller_context', 'configured_context') else 4096)
    assert calibration['models'][0]['num_ctx'] == (
        8192 if profile == 'base_context' else 2048 if profile == 'configured_context' else 4096)
    def no_load(model):
        pytest.fail('replay must not load a model')
    monkeypatch.setattr(run, 'live_stage', no_load)
    assert run.main([*common, '--phase', 'replay']) == 0
    replay = json.loads((tmp_path / 'replay/results.json').read_text())
    assert replay['summaries']['A']['new_provider_attempts'] == 0
    assert not replay['summaries']['A']['fresh']
    if profile == 'headroom':
        assert replay['summaries']['A-best']['new_provider_attempts'] == 0


def test_interrupted_call_refuses_unreported_resample(tmp_path, roster, tasks):
    r = runner(tmp_path, roster, tasks)
    run.append_json(r.record_path, dict(call_id='interrupted', pending=True))
    with pytest.raises(run.EvidenceError, match='resample'):
        runner(tmp_path, roster, tasks)


def test_calibration_gpu_failure_stops_for_replacement_and_log_error_aborts(monkeypatch, tmp_path, roster, tasks):
    from argparse import Namespace

    from test_benchmark_observer import backend
    raw, provider, _ = backend(monkeypatch, [])
    args = Namespace(output=tmp_path, max_tokens=512)
    code = dict(source_tree='tree', runner_blob='blob', harness_commit='commit')
    contexts = []
    def offload(model):
        if model:
            contexts.append(model.num_ctx)
            raise ValueError('GPU offload')
    monkeypatch.setattr(run, 'live_stage', offload)
    monkeypatch.setattr(run, 'unload', lambda: None)
    with pytest.raises(ValueError, match='stop for Ryan'):
        run.calibrate(args, tasks, roster, raw, ['a'*64]*4, code, {})
    assert contexts == [4096, 2048]
    assert not provider.called
    assert not json.loads((tmp_path / 'calibration.json').read_text())['complete']
    def evidence_failure(model):
        raise run.EvidenceError('cannot persist benchmark evidence')
    monkeypatch.setattr(run, 'live_stage', evidence_failure)
    with pytest.raises(run.EvidenceError):
        run.calibrate(args, tasks, roster, raw, ['a'*64]*4, code, {})


def test_candidate_ineligible_for_base_can_remain_solver():
    d = run.rank_models([40, 39, 30, 20], [0]*4, [False, True, True, True])
    assert d['base'] == 1 and d['best'] == 0
    assert d['headroom_steps'][0]['reason'] == 'C/D prompt fit or GPU residency'


def test_nonempty_limit_finish_scored_normally(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, _, _ = backend(monkeypatch, [reply('Answer: 18', tout=512, finish='length')] * 8)
    r = runner(tmp_path, roster, tasks, raw)
    assert all(row['score'] == 1 and not row['errors'] for row in r.graph_arm('A', 0))
    assert all(counts['share'] == 1 for counts in r.summaries['A']['role_limits'].values())


def test_guard_precedes_mixed_preruns(monkeypatch, tmp_path, roster, tasks):
    backend = Recording()
    monkeypatch.setattr(run, 'numeric_match', exact_match)
    with pytest.raises(ValueError, match='numeric_match'):
        runner(tmp_path, roster, tasks, backend).mixed()
    assert not backend.calls


def test_replay_missing_evidence_never_calls_provider(tmp_path, roster, tasks):
    backend = Recording()
    r = runner(tmp_path, roster, tasks, backend, replay_only=True)
    with pytest.raises(run.EvidenceError, match='replay'):
        r.graph_arm('A', 0)
    assert not backend.calls


def test_evidence_cannot_be_replaced_by_response_cache(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, _, _ = backend(monkeypatch, [reply()] * 8)
    r = runner(tmp_path, roster, tasks, raw)
    r.graph_arm('A', 0)
    # A response without its attempt records cannot establish fresh inference cost.
    r.log_path.unlink()
    with pytest.raises(run.EvidenceError, match='attempt'):
        runner(tmp_path, roster, tasks, raw)


def test_terminal_unknown_exception_replays_as_original_category(tmp_path, roster, tasks):
    class CustomFailure(Exception):
        pass
    def fail(*args):
        raise CustomFailure()
    r = runner(tmp_path, roster, tasks, Recording(failure=fail))
    rows = r.execute(['B3'], 0)['B3']
    r.outcomes_path.write_text('')
    replay = runner(tmp_path, roster, tasks)
    again = replay.execute(['B3'], 0)['B3']
    assert [r['errors'] for r in again] == [r['errors'] for r in rows]
    assert replay.raw.calls == []


def test_calibration_tries_smaller_context_after_gpu_failure(monkeypatch, tmp_path, roster, tasks):
    from argparse import Namespace

    from test_benchmark_observer import backend, reply
    raw, _, _ = backend(monkeypatch, [reply()] * 100)
    contexts = []
    def stage(model):
        if model:
            contexts.append((model.name, model.num_ctx))
            if model == roster[0]:
                raise ValueError('GPU offload')
    monkeypatch.setattr(run, 'live_stage', stage)
    monkeypatch.setattr(run, 'unload', lambda: None)
    monkeypatch.setattr(run, 'check_residency', lambda *args: {})
    monkeypatch.setattr(run, 'ollama', lambda *args, **kwargs: {})
    result = run.calibrate(Namespace(output=tmp_path, max_tokens=512), tasks, roster, raw,
                           ['a'*64]*4, dict(source_tree='tree', runner_blob='blob', harness_commit='commit'), {})
    assert result['models'][0]['num_ctx'] == 2048
    assert [ctx for name, ctx in contexts if name == roster[0].name][:2] == [4096, 2048]


def test_attempt_durations_with_fake_clock(monkeypatch, tmp_path, roster, tasks):
    from evoharness import llm
    from test_benchmark_observer import backend, reply
    clock = [0.0]
    def completion(**kwargs):
        clock[0] += 2
        if clock[0] == 2:
            raise TimeoutError()
        return reply()
    raw, provider, _ = backend(monkeypatch, [])
    provider.side_effect = completion
    raw._sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    monkeypatch.setattr(llm.time, 'monotonic', lambda: clock[0])
    r = runner(tmp_path, roster, tasks[:1], raw)
    r.graph_arm('A', 0)
    summary = r.summaries['A']
    assert summary['logical_calls'] == 1 and summary['provider_attempts'] == 2
    assert summary['provider_seconds'] == 4 and summary['retry_wait_seconds'] == 1
    assert [a['logical_seconds'] for a in r.attempts] == [5, 5]


def test_decision_checks_complete_selection_and_evidence(tmp_path):
    path = tmp_path / 'decision.json'
    incomplete = dict(namespace='ns', identity={}, selection={'base': 0}, selection_runs=[{}]*4,
                      development_ids=['q'], max_tokens=512, complete=True)
    path.write_text(json.dumps(incomplete))
    with pytest.raises(ValueError, match='incomplete'):
        run.matching_decision(path, 'ns', complete=True)


def test_model_file_order_context_and_judge(roster):
    models = [replace(m, num_ctx=ctx) for m, ctx in zip(reversed(roster), [2048, 8192, 4096, 2048])]
    for arm in ('A', 'C', 'D', 'E'):
        g, _, assigned = run.arm_spec(arm, models, 1)
        assert [assigned[i] for i in g.models] == (models if arm == 'E' else [models[1]] * g.n)
    assert assigned[g.models[-1]] == models[-1]


def test_a_best_uses_selected_spec_and_sample_500(tmp_path, roster, tasks):
    r = runner(tmp_path, roster, tasks)
    assert len(r.graph_arm('A-best', 2)) == 8
    assert all(model == roster[2] and sample == 500 for _, model, sample in r.raw.calls)


def test_later_mixed_solver_failure_skips_remaining_stages(tmp_path, roster, tasks):
    def fail(prompt, model, sample):
        if model == roster[1]:
            raise EmptyResponse()
    r = runner(tmp_path, roster, tasks, Recording(failure=fail))
    assert all(row['score'] == 0 for row in r.mixed())
    assert len(r.raw.calls) == 16
    assert {m for _, m, _ in r.raw.calls} == set(roster[:2])
    replay = runner(tmp_path, roster, tasks)
    replay.mixed()
    assert replay.raw.calls == []


def test_code_identity_checks_only_executing_code(monkeypatch):
    calls = []
    def output(command, **kwargs):
        calls.append(command)
        if command[1] == 'status':
            return ''
        return 'identity'
    def check(command, **kwargs):
        calls.append(command)
        assert kwargs['check']
    monkeypatch.setattr(run.subprocess, 'check_output', output)
    monkeypatch.setattr(run.subprocess, 'run', check)
    assert run.code_identity() == dict(source_tree='identity', runner_blob='identity', supervisor_blob='identity',
                                       harness_commit='identity')
    assert calls[0][-3:] == ['src/evoharness', 'benchmarks/run.py', 'benchmarks/supervise.py']
    assert ['git', 'rev-parse', 'HEAD:benchmarks/supervise.py'] in calls
    assert ['git', 'merge-base', '--is-ancestor', '36cf10a', 'HEAD'] in calls
    monkeypatch.setattr(run.subprocess, 'check_output', lambda *a, **kw: ' M benchmarks/run.py')
    with pytest.raises(ValueError, match='clean tracked'):
        run.code_identity()


@pytest.fixture
def offline_cli(monkeypatch, tmp_path, roster):
    """Real CLI and APIBackend, with an entirely in-process provider and Ollama server."""
    import hashlib
    from dataclasses import asdict
    from types import SimpleNamespace

    from test_benchmark_observer import backend, reply
    tasks = [dict(id=f'q{i}', prompt=f'q{i}', reference='18',
                  split='search' if i < 30 else 'select') for i in range(50)]
    taskfile = tmp_path / 'tasks.jsonl'
    taskfile.write_text(''.join(json.dumps(t) + '\n' for t in tasks))
    run.save_json(tmp_path / 'dataset.json', {'tasks_sha256': hashlib.sha256(taskfile.read_bytes()).hexdigest()})
    run.save_json(tmp_path / 'models.json', {'mixed': [asdict(m) for m in roster]})
    raw, provider, _ = backend(monkeypatch, [])
    state = SimpleNamespace(loaded=[], real_prompt=False, loads=[], offload=lambda: False,
                            response=None, raw=raw, provider=provider, tasks=tasks)

    def completion(**kw):
        state.real_prompt = True
        if state.response:
            return state.response(**kw)
        q = int(kw['messages'][0]['content'].split('Task: q')[1].split('\n')[0])
        return reply('Answer: 18' if q < 40 else 'Answer: 0')

    provider.side_effect = completion
    monkeypatch.setattr(run, 'APIBackend', lambda **kw: raw)
    monkeypatch.setattr(run, 'code_identity', lambda: dict(source_tree='tree', runner_blob='blob',
                                                         supervisor_blob='gate', harness_commit='commit'))
    monkeypatch.setattr(run, 'local_only', lambda *a, **kw: None)

    def api(path, payload=None, **kw):
        if path == '/api/tags':
            return {'models': [dict(name=f'model{i}', digest=str(i)*64) for i in range(4)]}
        if path == '/api/ps':
            rows = [dict(m) for m in state.loaded]
            if rows and state.offload():
                rows[0]['size_vram'] = 50
            return {'models': rows}
        state.loaded.clear()
        state.real_prompt = False
        if payload['keep_alive'] != 0:
            state.loads.append((payload['model'], payload['options']['num_ctx']))
            state.loaded.append(dict(name=payload['model'], context_length=payload['options']['num_ctx'],
                                     size=100, size_vram=100))
        return {}

    monkeypatch.setattr(run, 'ollama', api)
    common = ['--tasks', str(taskfile), '--models-file', str(tmp_path / 'models.json'),
              '--output', str(tmp_path), '--attended-services-stopped']
    state.invoke = lambda phase: run.main([*common, '--phase', phase])
    state.read = lambda name: json.loads((tmp_path / name).read_text())
    return state


def test_x1_replay_cache_proof_and_isolation(monkeypatch, tmp_path, roster):
    from test_benchmark_observer import backend, reply
    tasks = [dict(id=f'q{i}', prompt=f'q{i}', reference='18', split='search') for i in range(50)]
    raw, provider, _ = backend(monkeypatch, [reply()] * 1000)
    r = runner(tmp_path, roster, tasks, raw, phase='time')
    rows = r.execute(['A', 'B3', 'B5', 'C', 'D', 'E'], 0)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    calls = provider.call_count
    replay = runner(tmp_path, roster, tasks, raw, phase='time', replay_only=True)
    again = replay.execute(list(rows), 0)
    assert [r['answer'] for r in again['E']] == [r['answer'] for r in rows['E']]
    assert provider.call_count == calls
    assert replay.summaries['E']['node_cache_hits'] == 150
    assert r.summaries['B5']['response_cache_hits'] == 150
    assert replay.summaries['B5']['response_cache_hits'] == 400
    assert replay.summaries['E']['response_cache_hits'] == 200
    assert all(s['new_provider_attempts'] == 0 for s in replay.summaries.values())
    assert before == {name: (tmp_path / name).read_bytes() for name in before}
    assert list((tmp_path / 'replay').glob('sessions-*.jsonl'))
    assert list((tmp_path / 'replay').glob('node-hits-*.jsonl'))


@pytest.mark.parametrize('error,tokens', [('ThinkingExhausted', 3400), ('EmptyResponse', 3400),
                                        ('TimeoutError', 3400), ('ValueError', None), (None, None)])
def test_x2_rejected_prompt_fit(tmp_path, roster, tasks, error, tokens):
    r = runner(tmp_path, roster, tasks)
    r.attempts = [dict(model=roster[0].name, error_class=error, reply=None, input_tokens=tokens)]
    assert not run.validate_fit(r, 512)


def test_x2_empty_prompt_evidence(tmp_path, roster, tasks):
    assert not run.validate_fit(runner(tmp_path, roster, tasks), 512)


def test_x3_midcall_offload_calibration(offline_cli):
    s = offline_cli
    s.offload = lambda: (s.real_prompt and s.loaded[0]['name'] == 'model2'
                         and s.loaded[0]['context_length'] == 4096)
    assert s.invoke('calibrate') == 0
    assert s.read('calibration.json')['models'][2]['num_ctx'] == 2048
    assert [c for name, c in s.loads if name == 'model2'][:2] == [4096, 2048]


def test_x3_midcall_offload_base_ineligible(offline_cli):
    s = offline_cli
    assert s.invoke('calibrate') == 0
    s.offload = lambda: (s.real_prompt and s.loaded[0]['name'] == 'model0'
                         and '[input from agent' in s.provider.call_args.kwargs['messages'][0]['content'])
    assert s.invoke('select') == 0
    selection = s.read('dev-decision.json')['selection']
    assert selection['base'] == 1 and not selection['eligible'][0] and selection['a_best']


def test_x4_offloaded_call_never_committed(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, provider, _ = backend(monkeypatch, [reply()])
    def api(*a, **kw):
        return {'models': [dict(name='model0', context_length=4096, size=100,
                                size_vram=50 if provider.called else 100)]}
    monkeypatch.setattr(run, 'ollama', api)
    r = runner(tmp_path, roster, tasks[:1], raw, monitor=True)
    with pytest.raises(run.EvidenceError):
        r.graph_arm('A', 0)
    assert not [x for x in run.read_jsonl(r.record_path) if not x.get('pending')]
    assert not r.records and len(r.backend) == 0
    assert not run.read_jsonl(tmp_path / 'cache-fake-smoke.jsonl')
    for replay in (False, True):
        with pytest.raises(run.EvidenceError):
            runner(tmp_path, roster, tasks[:1], raw, replay_only=replay)
    assert provider.call_count == 1


def test_x5_limit_per_arm_and_role(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, _, _ = backend(monkeypatch, [reply(finish='length')] + [reply()] * 100)
    r = runner(tmp_path, roster, tasks, raw)
    r.execute(['A', 'B3', 'B5'], 0)
    assert run.limit_exceeded([r])  # A: 1/8; pooled solo role: 1/48.


def test_x5_failed_probes_excluded(offline_cli):
    from test_benchmark_observer import reply
    s = offline_cli
    def response(**kw):
        failed = kw['model'].endswith('model2') and kw['num_ctx'] == 4096
        return reply(tin=3400 if failed else 20)
    s.response = response
    assert s.invoke('calibrate') == 0
    calibration = s.read('calibration.json')
    assert len(calibration['role_limits']) == 4
    assert calibration['models'][2]['num_ctx'] == 8192


def test_x6_prompt_floor_blocks_smaller_context(offline_cli):
    from test_benchmark_observer import reply
    s = offline_cli
    s.response = lambda **kw: reply(tin=3400 if kw['num_ctx'] == 4096 else 20)
    s.offload = lambda: s.loaded[0]['context_length'] == 8192
    assert s.invoke('calibrate') == 1
    assert s.loads == [('model2', 4096), ('model2', 8192)]


def test_x6_base_shrink_requires_recalibration(offline_cli, capsys, tmp_path):
    s = offline_cli
    assert s.invoke('calibrate') == 0
    before = s.read('calibration.json')
    original_stage = run.live_stage
    def stage(model):
        if model and model.name.endswith('model0') and model.num_ctx >= 4096:
            # Only fail the base-fit probe, after all four solo selections.
            if len(list(tmp_path.glob('sessions-*-select-*.jsonl'))) == 4:
                raise ValueError('GPU residency')
        original_stage(model)
    from unittest.mock import patch
    with patch.object(run, 'live_stage', stage):
        assert s.invoke('select') == 1
    assert 'recalibrat' in capsys.readouterr().err.lower()
    assert s.read('calibration.json') == before


@pytest.mark.parametrize('check', ['labels', 'missing_timing'])
def test_x7_a_best_labels_and_required_timing(offline_cli, tmp_path, check):
    from test_benchmark_observer import reply
    s = offline_cli
    def response(**kw):
        q = int(kw['messages'][0]['content'].split('Task: q')[1].split('\n')[0])
        return reply('18' if q < (48 if kw['model'].endswith('model0') else 40) else '0')
    s.response = response
    for phase in ('calibrate', 'select', 'time'):
        assert s.invoke(phase) == 0
    d = s.read('dev-decision.json')
    if check == 'labels':
        assert d['timing']['A-best']['arm'] == 'A-best'
        assert all(r['arm'] == 'A-best' for r in s.read('results.json')['rows']['A-best'])
    else:
        del d['timing']['A-best']
        d['projection'] = run.feasibility({a: v['wall_seconds'] for a, v in d['timing'].items()})
        run.save_json(tmp_path / 'dev-decision.json', d)
        with pytest.raises(ValueError, match='incomplete'):
            run.matching_decision(tmp_path / 'dev-decision.json', d['namespace'], complete=True)


@pytest.mark.parametrize('phase', ['calibrate', 'select'])
@pytest.mark.parametrize('error', [EmptyResponse, TimeoutError])
def test_x8_transient_probe_stops_operator(offline_cli, capsys, phase, error):
    from test_benchmark_observer import reply
    s = offline_cli
    if phase == 'select':
        assert s.invoke('calibrate') == 0
    def response(**kw):
        if phase == 'calibrate' or '[input from agent' in kw['messages'][0]['content']:
            raise error()
        q = int(kw['messages'][0]['content'].split('Task: q')[1].split('\n')[0])
        return reply('18' if q < 40 else '0')
    s.response = response
    s.loads.clear()
    assert s.invoke(phase) == 1
    assert 'transient' in capsys.readouterr().err.lower()
    assert all(ctx == 4096 for _, ctx in s.loads)
    if phase == 'calibrate':
        assert s.loads == [('model2', 4096)]


def test_x9_timing_evidence_links(offline_cli, tmp_path):
    for phase in ('calibrate', 'select', 'time'):
        assert offline_cli.invoke(phase) == 0
    links = offline_cli.read('dev-decision.json').get('timing_evidence', {})
    assert set(links) == {'calls', 'records', 'outcomes', 'sessions', 'gpu', 'node-hits'}
    assert all(__import__('pathlib').Path(path).is_file() for path in links.values())


def test_x9_holm_headline_words(tmp_path, roster, tasks):
    r = runner(tmp_path, roster, tasks)
    rows = r.execute(['A', 'B3', 'C'], 0)
    for row in rows['A']:
        row['score'] = 0
    for row in rows['C']:
        row['score'] = 0
    run.report(tmp_path, rows, r.summaries, {})
    text = (tmp_path / 'RESULTS.md').read_text()
    assert 'Holm-corrected evidence supports improvement' in text
    assert 'Holm-corrected evidence does not support improvement' in text


def test_x10_numeric_key_guard(monkeypatch, tmp_path, roster, tasks):
    monkeypatch.setattr(run, 'numeric_key', lambda text: text)
    with pytest.raises(ValueError, match='numeric_key'):
        runner(tmp_path, roster, tasks)


@pytest.mark.parametrize('arm', ['A', 'B3', 'B5', 'C', 'D', 'E'])
@pytest.mark.parametrize('error,count', [(PromptTooLong, 1), (ThinkingExhausted, 1), (EmptyResponse, 3),
                                       (TimeoutError, 3), (ValueError, 1)])
def test_x10_mixed_failures_with_api_retries(monkeypatch, tmp_path, roster, tasks, arm, error, count):
    from test_benchmark_observer import backend, reply
    raw, provider, sleeps = backend(monkeypatch, [])
    def completion(**kw):
        if 'Task: question 0\n' in kw['messages'][0]['content']:
            raise error()
        return reply('Answer: 18')
    provider.side_effect = completion
    r = runner(tmp_path, roster, tasks, raw)
    rows = r.execute([arm], 0)[arm]
    assert len(rows) == 8 and rows[0]['score'] == 0
    assert all(row['score'] == 1 and not row['errors'] for row in rows[1:])
    failures = [a for a in r.attempts if a['question'] == 'q0']
    assert len(failures) == count and sleeps == ([1, 2] if count == 3 else [])
    assert r.summaries[arm]['agent_error_questions'] == 1
    calls = provider.call_count
    replay = runner(tmp_path, roster, tasks, raw, replay_only=True)
    again = replay.execute([arm], 0)[arm]
    assert [row['score'] for row in again] == [row['score'] for row in rows]
    assert provider.call_count == calls


def test_x11_tracked_artifacts():
    import subprocess
    names = ['tasks.jsonl', 'dataset.json', 'dev-decision.json', 'results.json', 'RESULTS.md']
    paths = [f'benchmarks/gsm8k/{name}' for name in names]
    result = subprocess.run(['git', 'check-ignore', '--no-index', *paths], cwd=run.ROOT,
                            capture_output=True, text=True)
    assert result.returncode == 1 and not result.stdout
    result = subprocess.run(['git', 'check-ignore', '--no-index', 'benchmarks/gsm8k/cache-example.jsonl',
                             'benchmarks/gsm8k/calls-example.jsonl', 'benchmarks/gsm8k/records-example.jsonl'],
                            cwd=run.ROOT, capture_output=True, text=True)
    assert len(result.stdout.splitlines()) == 3


def test_x11_smoke_report_isolation(offline_cli, tmp_path):
    for name in ('RESULTS.md', 'results.json'):
        (tmp_path / name).write_text('measured report')
    assert offline_cli.invoke('smoke') == 0
    assert (tmp_path / 'RESULTS.md').read_text() == 'measured report'
    assert (tmp_path / 'results.json').read_text() == 'measured report'
    assert (tmp_path / 'smoke/RESULTS.md').is_file()


def test_x11_timeout_classification():
    class ReadTimeout(Exception):
        pass
    assert run.error_type(ReadTimeout()) == 'Timeout'


def test_x11_unload_waits_for_release(monkeypatch):
    readings = iter([[{'name': 'model'}], [{'name': 'model'}], []])
    sleeps = []
    monkeypatch.setattr(run, 'ollama', lambda path, payload=None, **kw:
                        {'models': next(readings)} if path == '/api/ps' else {})
    monkeypatch.setattr(run.time, 'sleep', sleeps.append)
    run.unload()
    assert sleeps and sum(sleeps) <= 5


def test_x11_monitor_polling_and_durability(monkeypatch, tmp_path, roster, tasks):
    from test_benchmark_observer import backend, reply
    raw, _, _ = backend(monkeypatch, [reply()])
    intervals, timeouts, syncs = [], [], []
    class Event:
        def wait(self, interval):
            intervals.append(interval)
            return len(intervals) > 1
        def set(self):
            pass
    class Thread:
        def __init__(self, target, **kw):
            self.target = target
        def start(self):
            self.target()
        def join(self):
            pass
    def api(path, **kw):
        timeouts.append(kw.get('timeout'))
        return {'models': [dict(name='model0', size=100, size_vram=100, context_length=4096)]}
    monkeypatch.setattr(run.threading, 'Event', Event)
    monkeypatch.setattr(run.threading, 'Thread', Thread)
    monkeypatch.setattr(run, 'ollama', api)
    monkeypatch.setattr(run.os, 'fsync', lambda fd: syncs.append(fd))
    runner(tmp_path, roster, tasks[:1], raw, monitor=True).graph_arm('A', 0)
    assert intervals == [1.0, 1.0] and timeouts == [5, 5, 5]
    assert len(syncs) == 5  # pending + attempt + terminal record + outcome + session


@pytest.mark.parametrize('think', [False, True, None])
def test_z1_live_stage_chat_load(monkeypatch, roster, think):
    requests = []
    monkeypatch.setattr(run, 'unload', lambda: requests.append(('unload', None)))
    def api(path, payload=None):
        requests.append((path, payload))
        return {'models': [dict(name='model0', size=100, size_vram=100, context_length=4096)]}
    monkeypatch.setattr(run, 'ollama', api)
    run.live_stage(replace(roster[0], think=think))
    body = dict(model='model0', messages=[], keep_alive=-1, options={'num_ctx': 4096},
                truncate=False, shift=False, stream=False)
    if think is not None:
        body['think'] = think
    assert requests == [('unload', None), ('/api/chat', body), ('/api/ps', None)]


@pytest.mark.skipif(os.environ.get('EVOHARNESS_OLLAMA') != 'http://localhost:11434',
                    reason='rig only: set EVOHARNESS_OLLAMA=http://localhost:11434')
def test_z1_live_first_call_keeps_model_loaded():
    import threading

    from evoharness.llm import APIBackend
    model = ModelSpec('ollama_chat/llama3.2:latest', 0, 0, num_ctx=4096, think=False)
    backend = APIBackend(api_base='http://localhost:11434', max_tokens=64, timeout=30, retries=0)
    assert backend._api_base(model) == 'http://localhost:11434'
    stop, ready = threading.Event(), threading.Event()
    readings, failures = [], []
    def watch():
        try:
            while not stop.is_set():
                readings.append(run.ollama('/api/ps', timeout=5))
                ready.set()
                if stop.wait(0.1):
                    break
        except BaseException as exc:
            failures.append(exc)
            ready.set()
    thread = None
    try:
        run.live_stage(model)
        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        assert ready.wait(6), 'loaded-model polling did not start'
        assert not failures
        assert backend.complete('Reply with the number 18 only.', model).text.strip()
    finally:
        stop.set()
        if thread is not None:
            thread.join()
        run.unload()
    assert not failures
    assert readings and all(reading.get('models') for reading in readings)


@pytest.mark.parametrize('when', ['before', 'watch', 'after'])
@pytest.mark.parametrize('failure', ['timeout', 'connection', 'invalid_json', 'residency'])
def test_z2_monitor_failure_classification(monkeypatch, tmp_path, roster, tasks, when, failure):
    from urllib.error import URLError

    errors = {'timeout': TimeoutError(), 'connection': URLError('unavailable'),
              'invalid_json': json.JSONDecodeError('invalid', '', 0)}
    checks = []
    class Event:
        def wait(self, interval):
            return len(checks) >= 2
        def set(self):
            pass
    class Thread:
        def __init__(self, target, **kw):
            self.target = target
        def start(self):
            self.target()
        def join(self):
            pass
    def api(path, **kw):
        checks.append(path)
        failed = len(checks) == {'before': 1, 'watch': 2, 'after': 3}[when]
        if failed and failure != 'residency':
            raise errors[failure]
        return {'models': [dict(name='model0', context_length=4096, size=100,
                                size_vram=50 if failed else 100)]}
    monkeypatch.setattr(run.threading, 'Event', Event)
    monkeypatch.setattr(run.threading, 'Thread', Thread)
    monkeypatch.setattr(run, 'ollama', api)
    r = runner(tmp_path, roster, tasks[:1], monitor=True)
    with pytest.raises(run.EvidenceError) as caught:
        r.graph_arm('A', 0)
    assert type(caught.value) is (run.ResidencyError if failure == 'residency' else run.EvidenceError)
    if failure != 'residency':
        assert caught.value.__cause__ is errors[failure]
    assert len(r.raw.calls) == (0 if when == 'before' else 1)
    assert not r.records and len(r.backend) == 0


@pytest.mark.parametrize('phase', ['calibrate', 'select'])
def test_z2_monitor_transport_stops_phase(monkeypatch, offline_cli, capsys, phase):
    s = offline_cli
    if phase == 'select':
        assert s.invoke('calibrate') == 0
    original_api = run.ollama
    def api(path, *args, **kwargs):
        if path == '/api/ps' and s.loaded and s.real_prompt:
            prompt = s.provider.call_args.kwargs['messages'][0]['content']
            if phase == 'calibrate' or '[input from agent' in prompt:
                raise TimeoutError()
        return original_api(path, *args, **kwargs)
    monkeypatch.setattr(run, 'ollama', api)
    s.loads.clear()
    assert s.invoke(phase) == 1
    assert 'GPU residency evidence unavailable' in capsys.readouterr().err
    expected = [('model2', 4096)] if phase == 'calibrate' else [
        *[(f'model{i}', 4096) for i in range(4)], ('model0', 4096)]
    assert s.loads == expected
    if phase == 'select':
        assert 'eligible' not in s.read('dev-decision.json')['selection']


@pytest.mark.parametrize('fits_4096', [True, False])
def test_z3_base_fit_tries_remaining_context(offline_cli, capsys, fits_4096):
    from test_benchmark_observer import reply
    s = offline_cli
    s.offload = lambda: s.loaded[0]['name'] == 'model0' and s.loaded[0]['context_length'] == 4096
    assert s.invoke('calibrate') == 0
    assert s.read('calibration.json')['models'][0]['num_ctx'] == 2048
    def response(**kw):
        q = int(kw['messages'][0]['content'].split('Task: q')[1].split('\n')[0])
        base_probe = kw['model'].endswith('model0') and '[input from agent' in kw['messages'][0]['content']
        return reply('18' if q < 40 else '0', tin=1500 if base_probe else 20)
    s.response = response
    s.offload = lambda: (s.real_prompt and s.loaded[0]['name'] == 'model0'
                         and s.loaded[0]['context_length'] in ((8192,) if fits_4096 else (8192, 4096)))
    s.loads.clear()
    result = s.invoke('select')
    # The first model0 load is solo selection; the remainder are its C/D probes.
    contexts = [ctx for name, ctx in s.loads if name == 'model0'][1:]
    assert list(dict.fromkeys(contexts)) == [2048, 8192, 4096]
    decision = s.read('dev-decision.json')
    fits = [fit for fit in decision['base_fit'] if fit['model'] == 0]
    assert [fit['context'] for fit in fits] == [2048, 8192, 4096]
    assert fits[1]['failure'] == 'ResidencyError'
    if fits_4096:
        assert result == 1 and fits[2]['fit']
        assert s.read('calibration.json')['models'][0]['num_ctx'] == 4096
        assert 'repeat selection' in capsys.readouterr().err
        assert 'base context changed' in decision['invalid']
    else:
        assert result == 0 and fits[2]['failure'] == 'ResidencyError'
        assert decision['selection']['base'] == 1 and not decision['selection']['eligible'][0]


@pytest.fixture
def supervisor(tmp_path):
    from types import SimpleNamespace

    unit = dict(InvocationID='inv', ActiveState='active', ExecStopPost='/restore', RuntimeMaxUSec='2h')
    state = tmp_path / 'evoharness-bench/state.json'
    state.parent.mkdir()
    state.write_text(json.dumps(dict(INVOCATION_ID='inv', status='stopped-verified')))
    system = SimpleNamespace(env=dict(XDG_RUNTIME_DIR=str(tmp_path), INVOCATION_ID='inv'),
                             cgroup=lambda pid: '0::/user.slice/evoharness-bench.service\n',
                             processes=lambda: [], pid=10, unit=unit, state=state, colibri='inactive')

    def command(*cmd, **kw):
        assert cmd[:3] == ('systemctl', '--user', 'show')
        if cmd[3] == 'colibri-hermes.service':
            return 'ActiveState=' + system.colibri
        assert cmd[3] == 'evoharness-bench.service'
        return '\n'.join(f'{k}={v}' for k, v in unit.items())

    system.command = command
    return system


def test_t23_invocation_and_cgroup(supervisor):
    supervisor.env.pop('INVOCATION_ID')
    with pytest.raises(ValueError, match='INVOCATION_ID'):
        run.admission('test', False, supervisor)
    supervisor.env['INVOCATION_ID'] = 'inv'
    supervisor.cgroup = lambda pid: '0::/other-evoharness-bench.service'
    with pytest.raises(ValueError, match='cgroup'):
        run.admission('test', False, supervisor)


@pytest.mark.parametrize('key,value', [('ActiveState', 'inactive'), ('InvocationID', 'old'),
                                       ('ExecStopPost', ''), ('RuntimeMaxUSec', 'infinity'),
                                       ('RuntimeMaxUSec', '')])
def test_t24_live_unit(supervisor, key, value):
    supervisor.unit[key] = value
    with pytest.raises(ValueError, match=key):
        run.admission('test', False, supervisor)


@pytest.mark.parametrize('key,value', [('INVOCATION_ID', 'old'), ('status', 'recorded')])
def test_t25_stale_state(supervisor, key, value):
    d = json.loads(supervisor.state.read_bytes())
    d[key] = value
    supervisor.state.write_text(json.dumps(d))
    with pytest.raises(ValueError, match=key):
        run.admission('test', False, supervisor)


@pytest.mark.parametrize('service', ['voice', 'active', 'deactivating'])
def test_t26_live_services(supervisor, service):
    if service == 'voice':
        supervisor.processes = lambda: [(11, ['python', '/app/voice_typer_whisper.py'])]
    else:
        supervisor.colibri = service
    with pytest.raises(ValueError, match='voice' if service == 'voice' else 'Colibri'):
        run.admission('test', False, supervisor)


def test_t27_no_attested_test(supervisor):
    supervisor.env.clear()
    with pytest.raises(ValueError, match='INVOCATION_ID'):
        run.admission('test', True, supervisor)


def test_t28_approval_bytes(tmp_path, monkeypatch, supervisor):
    import hashlib

    ns = run.digest({})
    path = tmp_path / 'dev-decision.json'
    ids = list(range(50))
    rows = [dict(question=i, score=0, errors=[]) for i in ids]
    runs = [dict(model=i, rows=rows, summary=dict(fresh=True, questions=50),
                 **dict.fromkeys(('calls', 'records', 'outcomes', 'sessions'), str(path))) for i in range(4)]
    walls = dict.fromkeys(('A', 'B3', 'B5', 'C', 'D', 'E'), 1)
    d = dict(identity={}, namespace=ns, complete=True, gpu_passed=True, cache_passed=True,
             selection=run.rank_models([0]*4, [0]*4), selection_runs=runs, development_ids=ids,
             max_tokens=512, owner_review_required=True, projection=run.feasibility(walls),
             timing={a: dict(wall_seconds=t) for a, t in walls.items()})
    data = json.dumps(d, indent=2).encode() + b'\r\n'
    sha = hashlib.sha256(data).hexdigest()
    services = run.admission('test', False, supervisor)
    for flag, value in [('gpu_passed', False), ('cache_passed', False), ('complete', False), ('gpu_passed', 'no')]:
        path.write_text(json.dumps({**d, flag: value}))
        with pytest.raises(ValueError, match='incomplete'):
            run.approved_decision(path, ns, hashlib.sha256(path.read_bytes()).hexdigest(), services)
    path.write_bytes(data)
    for value in (None, '0'*64):
        with pytest.raises(ValueError, match='owner-approved-decision'):
            run.approved_decision(path, ns, value, services)
    loads = json.loads

    def swap(raw):
        path.write_text('{}')
        return loads(raw)

    monkeypatch.setattr(run.json, 'loads', swap)
    assert run.approved_decision(path, ns, sha, services) == d
    assert services['decision_sha256'] == sha and services['mechanism'] == 'supervisor'


def test_t29_admission_records(supervisor, offline_cli, tmp_path):
    for split in ('dev', 'test'):
        services = run.admission(split, False, supervisor)
        assert services['mechanism'] == 'supervisor' and services['invocation_id'] == 'inv'
        assert services['unit'] == 'evoharness-bench.service'
    supervisor.unit['RuntimeMaxUSec'] = 'infinity'
    args = ['--tasks', str(tmp_path / 'tasks.jsonl'), '--models-file', str(tmp_path / 'models.json'),
            '--output', str(tmp_path), '--limit', '5']
    assert run.main(args, system=supervisor) == 0
    assert offline_cli.read('smoke/results.json')['metadata']['services'] == {**services, 'supervisor_blob': 'gate'}
    supervisor.env.clear()
    with pytest.raises(ValueError, match='attended-services-stopped'):
        run.admission('dev', False, supervisor)
    assert offline_cli.invoke('smoke') == 0
    meta = json.loads((tmp_path / 'smoke/results.json').read_bytes())['metadata']
    assert meta['services']['mechanism'] == 'operator_attestation'


def test_test_cli_outside_supervisor(monkeypatch, capsys):
    monkeypatch.delenv('INVOCATION_ID', raising=False)
    monkeypatch.setattr(run, 'APIBackend', lambda **kw: pytest.fail('constructed backend'))
    assert run.main(['--split', 'test']) == 2
    assert 'INVOCATION_ID' in capsys.readouterr().err


@pytest.mark.parametrize('option', [['--phase', 'smoke'], ['--phase', 'time'],
                                    ['--arms', 'A,B3,B5,C,D,E'], ['--limit', '1']])
def test_test_cli_no_overrides(option, supervisor, offline_cli):
    with pytest.raises(SystemExit) as exc:
        run.main(['--split', 'test', *option], system=supervisor)
    assert exc.value.code == 2


def test_runner_defaults():
    dev = run.runner_args([])
    assert (dev.phase, dev.arms) == ('smoke', 'A,B3,B5,C,D,E')
    test = run.runner_args(['--split', 'test'])
    assert test.phase is test.arms is test.limit is None


@pytest.fixture
def approved_test(offline_cli, supervisor, tmp_path):
    import hashlib

    from test_benchmark_observer import reply
    s = offline_cli
    questions = [dict(id=f'q{i}', prompt=f'q{i}', reference='18', split='test') for i in range(250, 49, -1)]
    tasks = tmp_path / 'tasks.jsonl'
    tasks.write_text(''.join(json.dumps(t) + '\n' for t in [*s.tasks, *questions]))
    run.save_json(tmp_path / 'dataset.json', {'tasks_sha256': hashlib.sha256(tasks.read_bytes()).hexdigest()})

    def response(**kw):
        q = int(kw['messages'][0]['content'].split('Task: q')[1].split('\n')[0])
        return reply('18' if q < (48 if kw['model'].endswith('model0') else 40) else '0')

    s.response = response
    for phase in ('calibrate', 'select', 'time'):
        assert s.invoke(phase) == 0
    s.decision = s.read('dev-decision.json')
    assert s.decision['selection']['a_best']
    s.ids = [t['id'] for t in questions]
    s.provider.reset_mock()
    path = tmp_path / 'dev-decision.json'

    def invoke(seconds=1, approval='correct'):
        for summary in s.decision['timing'].values():
            summary['wall_seconds'] = seconds
        s.decision['projection'] = run.feasibility(dict.fromkeys(s.decision['timing'], seconds))
        run.save_json(path, s.decision)
        s.sha = hashlib.sha256(path.read_bytes()).hexdigest()
        args = ['--split', 'test', '--tasks', str(tasks), '--models-file', str(tmp_path / 'models.json'),
                '--output', str(tmp_path)]
        if approval:
            args += ['--owner-approved-decision', s.sha if approval == 'correct' else approval]
        return run.main(args, system=supervisor)

    s.test = invoke
    return s


def test_approved_test_directory(approved_test, tmp_path, monkeypatch):
    def check(directory, *args, **kwargs):
        assert directory == tmp_path / 'test' and directory.is_dir()
        raise run.EvidenceError('stop before execution')

    monkeypatch.setattr(run, 'Runner', check)
    assert approved_test.test() == 1


def test_approved_test_full_and_resume(approved_test, tmp_path):
    from pathlib import Path
    s = approved_test
    assert s.test() == 0
    first = s.read('test/results.json')
    assert set(first['rows']) == {'A', 'B3', 'B5', 'C', 'D', 'E', 'A-best'}
    for rows in first['rows'].values():
        assert [r['question'] for r in rows] == s.ids[:200]
    assert s.test() == 0
    again = s.read('test/results.json')
    assert again['metadata']['resumed']
    assert 'resumed' in again['headline'] and 'wall times are not continuous' in again['headline']
    assert again['headline'] in (tmp_path / 'test/RESULTS.md').read_text()
    meta = first['metadata']
    assert not meta['resumed'] and meta['fit_passed'] and not meta['limit_exceeded']
    assert meta['identity']['split'] == 'test'
    assert meta['services'] == dict(mechanism='supervisor', unit='evoharness-bench.service',
                                    invocation_id='inv', decision_sha256=s.sha, supervisor_blob='gate')
    for key in ('calls', 'records', 'outcomes', 'sessions', 'gpu', 'node-hits'):
        path = Path(meta[key])
        assert path.is_file() and path.parent == tmp_path / 'test' and path.name.startswith(key + '-')


def test_approved_test_reduced(approved_test, tmp_path, capsys):
    from test_benchmark_observer import reply
    s = approved_test
    calibration = (tmp_path / 'calibration.json').read_bytes()
    s.response = lambda **kw: reply(finish='length', tin=3400)
    capsys.readouterr()
    assert s.test(seconds=2000) == 0
    data = s.read('test/results.json')
    assert set(data['rows']) == {'A', 'B3', 'C', 'D', 'E', 'A-best'}
    for rows in data['rows'].values():
        assert [r['question'] for r in rows] == s.ids[:150]
    assert {c['comparator'] for c in data['exploratory_vs_vote']} == {'B3'}
    report = (tmp_path / 'test/RESULTS.md').read_text()
    assert 'B5 omitted' in report and 'using B3' in report and 'reduced from 200 to 150' in report
    assert not data['metadata']['fit_passed'] and data['metadata']['limit_exceeded']
    assert 'warning' in capsys.readouterr().err.lower()
    assert s.read('dev-decision.json') == s.decision
    assert (tmp_path / 'calibration.json').read_bytes() == calibration


@pytest.mark.parametrize('case,message', [('stop', 'stop for Ryan'), ('namespace', 'stale'),
                                          ('wrong', 'owner-approved-decision'), ('missing', 'owner-approved-decision')])
def test_approved_test_refusals(approved_test, tmp_path, capsys, case, message):
    s = approved_test
    if case == 'namespace':
        s.decision['namespace'] = 'stale'
    assert s.test(seconds=3000 if case == 'stop' else 1,
                  approval={'wrong': '0'*64, 'missing': None}.get(case, 'correct')) == 1
    assert message in capsys.readouterr().err
    assert not s.provider.called and not (tmp_path / 'test').exists()
