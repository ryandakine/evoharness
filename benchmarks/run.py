#!/usr/bin/env python3
"""Local GSM8K benchmark. Test execution is deliberately gated.

Run from the repository root with the installed evoharness environment. Calibration,
selection and timing have separate caches; replay/resume never establish fresh cost.
No dotenv loader, service control, downloads, or implicit model replacement lives here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from urllib.request import ProxyHandler, Request, build_opener

from evoharness import executor
from evoharness.cli import PRESETS, load_spec
from evoharness.executor import AgentError, Task, numeric_key, numeric_match, run_genome
from evoharness.fitness import Evaluator, majority_vote_detail
from evoharness.genome import Genome
from evoharness.llm import APIBackend, CachedBackend, ModelSpec, Response
from evoharness.mixed import resolve_mixed_models
from evoharness.scoring import bootstrap_ci, paired_bootstrap

if __package__:
    from . import supervise
else:
    import supervise

ROOT = Path(__file__).resolve().parents[1]
BASES = {'A': 0, 'B3': 100, 'B5': 100, 'C': 200, 'D': 300, 'E': 400, 'A-best': 500}
DEFAULT_ARMS = 'A,B3,B5,C,D,E'
POLICY = 'gsm8k-v1'
RETRY = dict(timeout=120, retries=2, retry_backoff=1.0)
ERRORS = ('PromptTooLong', 'ThinkingExhausted', 'EmptyResponse', 'Timeout', 'Other')


class EvidenceError(BaseException):
    """Infrastructure/evidence failure, never scored as an agent error by the executor."""


class ResidencyError(EvidenceError):
    """A workload failed GPU residency, rather than evidence persistence."""


def read_jsonl(path):
    if not Path(path).exists():
        return []
    # Fail closed on truncated evidence, unlike the general response cache.
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def append_json(path, record, *, durable=True):
    try:
        with Path(path).open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, sort_keys=True) + '\n')
            f.flush()
            if durable:
                os.fsync(f.fileno())
    except OSError as exc:
        raise EvidenceError('cannot persist benchmark evidence') from exc


def save_json(path, data):
    path = Path(path)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    temp.replace(path)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def evaluator(tasks, backend, models, roles, *, scorer=numeric_match):
    ev = Evaluator(tasks, backend, models, roles, scorer=scorer, max_workers=1)
    if ev.scorer is not numeric_match or numeric_match('$18.00', '18') != 1 or numeric_match('1000001', '1000000') != 0:
        raise ValueError('benchmark requires numeric_match (identity and canary checks)')
    if (numeric_key is not executor.numeric_key or numeric_key('$18.00') != numeric_key('18')
            or numeric_key('1000001') == numeric_key('1000000')):
        raise ValueError('benchmark requires numeric_key (identity and canary checks)')
    return ev


def arm_spec(arm, roster, base):
    preset = {'A': 'solo', 'A-best': 'solo', 'C': 'committee', 'D': 'debate', 'E': 'mixed'}[arm]
    spec = dict(PRESETS[preset])
    if arm == 'E':
        spec.update(models=[asdict(m) for m in roster], nodes=[{'role': i, 'model': i} for i in range(4)])
    return load_spec(spec, roster[base])


def solver_prefix(g, node):
    return Genome(g.roles[:node + 1], g.models[:node + 1], set())


def error_type(exc):
    if isinstance(exc, AgentError):
        exc = exc.__cause__
    name = type(exc).__name__
    if name in ERRORS:
        return name
    if isinstance(exc, TimeoutError) or 'timeout' in name.lower():
        return 'Timeout'
    return 'Other'


def rank_models(scores, errors, eligible=None):
    if len(scores) != 4 or len(errors) != 4:
        raise ValueError('four complete solo results required')
    eligible = [True] * 4 if eligible is None else eligible
    ranking = sorted(range(4), key=lambda i: (-scores[i], errors[i], i))
    steps = []
    base = None
    for i in ranking:
        if scores[i] > 45:
            steps.append({'model': i, 'reason': 'above 45/50'})
        elif not eligible[i]:
            steps.append({'model': i, 'reason': 'C/D prompt fit or GPU residency'})
        else:
            base = i
            break
    if base is None:
        raise ValueError('no eligible base at or below 45/50; stop for Ryan')
    return dict(scores=scores, errors=errors, ranking=ranking, best=ranking[0], base=base,
                tie_break='correct descending, agent errors ascending, roster order',
                tie_occurred=len(set(scores)) != 4, headroom_steps=steps,
                a_best=base != ranking[0], eligible=eligible)


def feasibility(walls):
    projections = []
    vote, count = 'B5', 200
    for step in range(3):
        arms = ['A', vote, 'C', 'D', 'E'] + (['A-best'] if 'A-best' in walls else [])
        seconds = count / 50 * sum(walls[a] for a in arms)
        projections.append(dict(test_count=count, vote_arm=vote, seconds=seconds))
        if seconds <= 12 * 3600:
            break
        if step == 0:
            vote = 'B3'
        elif step == 1:
            count = 150
    return dict(projections=projections, vote_arm=vote, test_count=count, stop_for_owner=seconds > 12 * 3600,
                note='Upper bound: scaling by question count also scales one-time model loads.')


def local_only(models, backend, *, env=None, cwd=None, env_file=None):
    env = os.environ if env is None else env
    cwd = Path.cwd() if cwd is None else Path(cwd)
    # No values or variable names from untrusted input are printed.
    keys = re.compile(r'(API_?(KEY|TOKEN)|ACCESS_?TOKEN|AUTH_?TOKEN|SECRET|PASSWORD|CREDENTIAL|'
                      r'TOKEN$|KEY_ID$)', re.I)
    if any(keys.search(key) for key in env):
        raise ValueError('credential-bearing environment refused while task 19 is open')
    if env_file or any((p / '.env').exists() for p in (cwd, *cwd.parents)):
        raise ValueError('dotenv configuration refused; run from a credential-free working directory')
    if getattr(backend, '_api_key', None) is not None:
        raise ValueError('credential-bearing backend refused')
    for m in models:
        if not m.name.startswith('ollama_chat/') or m.api_key_env or m.price_in or m.price_out:
            raise ValueError('only unpriced credential-free ollama_chat models are allowed')
        endpoint = backend._api_base(m) if hasattr(backend, '_api_base') else m.api_base or 'http://localhost:11434'
        u = urlparse(endpoint)
        if (u.scheme != 'http' or u.hostname not in ('localhost', '127.0.0.1', '::1') or u.port != 11434
                or u.username or u.password or u.path not in ('', '/') or u.query or u.fragment):
            raise ValueError('effective endpoint must be loopback Ollama on port 11434')
        if m.num_ctx not in (2048, 4096, 8192) or m.think is not False:
            raise ValueError('models require think:false and num_ctx in 2048,4096,8192')


def code_identity(root=ROOT):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, text=True).strip()
    paths = ['src/evoharness', 'benchmarks/run.py', 'benchmarks/supervise.py']
    if git('status', '--porcelain', '--untracked-files=all', '--', *paths):
        raise ValueError('official measurements require clean tracked ' + ', '.join(paths))
    subprocess.run(['git', 'merge-base', '--is-ancestor', '36cf10a', 'HEAD'], cwd=root, check=True)
    return dict(source_tree=git('rev-parse', 'HEAD:src/evoharness'),
                supervisor_blob=git('rev-parse', 'HEAD:benchmarks/supervise.py'),
                runner_blob=git('rev-parse', 'HEAD:benchmarks/run.py'), harness_commit=git('rev-parse', 'HEAD'))


def namespace(models, digests, backend, code, dataset, split='dev'):
    facts = dict(models=[dict(name=m.name, digest=d, fingerprint=backend.fingerprint(m))
                        for m, d in zip(models, digests)],
                 code={k: code[k] for k in ('source_tree', 'runner_blob')}, dataset=dataset,
                 split=split, sample_policy=POLICY,
                 retry={k: getattr(backend, k, v) for k, v in RETRY.items()})
    return digest(facts), facts


def load_tasks(path, limit=None):
    return development_tasks(read_jsonl(path), limit)


def development_tasks(rows, limit):
    if len({x['id'] for x in rows}) != len(rows):
        raise ValueError('duplicate task IDs')
    dev = [x for x in rows if x['split'] in ('search', 'select')]
    if not dev or any(not x.get('prompt') or not x.get('reference') for x in dev):
        raise ValueError('invalid development tasks')
    return dev if limit is None else dev[:limit]


def check_residency(data, name, context):
    rows = data.get('models', [])
    if len(rows) != 1:
        raise ValueError('GPU check requires exactly one loaded model')
    m = rows[0]
    if ((m.get('name') or m.get('model')) != name or m.get('context_length') != context
            or not isinstance(m.get('size'), int) or m['size'] <= 0
            or not isinstance(m.get('size_vram'), int) or m['size_vram'] < m['size']):
        raise ValueError('GPU check missing, ambiguous, wrong context, or partial residency')
    return m


def ollama(path, payload=None, *, timeout=120):
    # Ignore proxy variables: the model server and GPU probe must be the same rig.
    req = Request('http://localhost:11434' + path,
                  data=None if payload is None else json.dumps(payload).encode(),
                  headers={'Content-Type': 'application/json'})
    with build_opener(ProxyHandler({})).open(req, timeout=timeout) as response:
        return json.load(response)


def unload():
    for m in ollama('/api/ps').get('models', []):
        ollama('/api/generate', {'model': m['name'], 'keep_alive': 0})
    for attempt in range(11):
        if ollama('/api/ps', timeout=5).get('models') == []:
            return
        if attempt < 10:
            time.sleep(0.5)
    raise EvidenceError('could not establish empty GPU stage')


def live_stage(model):
    unload()
    if model is None:
        return
    payload = dict(model=model.name.split('/', 1)[1], messages=[], keep_alive=-1,
                   options={'num_ctx': model.num_ctx}, truncate=False, shift=False, stream=False)
    if model.think is not None:
        payload['think'] = model.think
    ollama('/api/chat', payload)
    check_residency(ollama('/api/ps'), model.name.split('/', 1)[1], model.num_ctx)


class Runner:
    """Serial benchmark driver and context adapter around the existing response cache.

    Successful logical calls and terminal failures are persisted before scoring. Replaying
    E's original solver prefixes through these records rebuilds the executor's own keys.
    """

    def __init__(self, directory, tasks, models, backend, *, namespace, phase='smoke', digests=None,
                 response_cache=True, stage=None, clock=time.monotonic, event=None, monitor=False,
                 replay_only=False):
        evaluator([Task(t['prompt'], t['reference']) for t in tasks], backend, models, PRESETS['solo']['roles'])
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.tasks, self.models, self.raw = tasks, models, backend
        self.namespace, self.phase = namespace, phase
        self.run_id, self.session = namespace, uuid.uuid4().hex
        self.clock, self.event = clock, event or (lambda e: None)
        self.replay_only = replay_only
        self.stage = (lambda m: None) if replay_only else stage or (lambda m: None)
        self.monitor = monitor and not replay_only
        self.digests = dict(zip((m.name for m in models), digests or ['offline'] * len(models)))
        stem = f'{namespace}-{phase}'
        self.log_path = self.directory / f'calls-{stem}.jsonl'
        self.outcomes_path = self.directory / f'outcomes-{stem}.jsonl'
        self.record_path = self.directory / f'records-{stem}.jsonl'
        self.sessions_path = self.directory / f'sessions-{stem}.jsonl'
        # Residency must pass before CachedBackend sees a response and persists it.
        checked = SimpleNamespace(complete=self.provider_complete, fingerprint=backend.fingerprint)
        self.backend = (CachedBackend(checked, cache_path=self.directory / f'cache-{stem}.jsonl')
                        if response_cache else checked)
        self.records = {r['call_id']: r for r in read_jsonl(self.record_path)}
        if any(r.get('pending') for r in self.records.values()):
            raise EvidenceError('interrupted provider call has no terminal evidence; refusing to resample')
        self.outcomes = {(r['arm'], r['question']): r for r in read_jsonl(self.outcomes_path)}
        self.attempts = read_jsonl(self.log_path)
        self.previous_sessions = read_jsonl(self.sessions_path)
        self.log_directory = self.directory / 'replay' if replay_only else self.directory
        self.log_directory.mkdir(parents=True, exist_ok=True)
        if replay_only:
            self.sessions_path = self.log_directory / self.sessions_path.name
            self.outcomes_path = self.log_directory / self.outcomes_path.name
        self.summaries, self.context, self.call_ids = {}, {}, []
        self.node_hits, self.response_hits = [], []
        self.replayed = set()
        self.progress = {}
        self.role_table = []
        if hasattr(backend, 'attempt_observer'):
            backend.attempt_observer = self.observe
        # Any attempt without a durable logical outcome is ambiguous after interruption.
        if {r['call_id'] for r in self.attempts} - self.records.keys():
            raise EvidenceError('incomplete logical call evidence; use a fresh phase, do not resample silently')
        counts = Counter(r['call_id'] for r in self.attempts)
        for call_id, record in self.records.items():
            if record.get('attempt_count', 0) != counts[call_id]:
                raise EvidenceError('incomplete provider attempt evidence; refusing cache-only cost claims')

    def fingerprint(self, model):
        return self.raw.fingerprint(model)

    def observe(self, record):
        record = {**self.context, **record, 'run': self.run_id, 'phase': self.phase, 'split': 'dev',
                  'session': self.session, 'model_digest': self.digests[record['model']]}
        append_json(self.log_path, record)
        self.attempts.append(record)

    def complete(self, prompt, model, sample=0):
        role = prompt.split('\n\nTask:', 1)[0]
        node = self.role_table.index(role)
        call_id = digest([self.namespace, self.phase, self.context['question'], self.context['arm'],
                          node, self.fingerprint(model), sample, prompt])
        self.context.update(node=node, role=role, sample=sample, call_id=call_id)
        self.call_ids.append(call_id)
        old = self.records.get(call_id)
        if old:
            if old['session'] != self.session:
                self.replayed.add(call_id)
            if old['error']:
                # Recreated exception keeps voting's bare and graph's wrapped error paths.
                from evoharness import llm
                error = getattr(llm, old['error'], TimeoutError if old['category'] == 'Timeout' else ValueError)
                raise error('persisted terminal failure')
            self.response_hits.append(call_id)
            return Response(**old['response'])
        if self.replay_only:
            raise EvidenceError('replay lacks a persisted logical call; refusing a new provider attempt')
        old_hits = getattr(self.backend, 'hits', 0)
        record = dict(self.context, call_id=call_id, model=model.name, sample=sample, prompt=prompt,
                      fingerprint=self.fingerprint(model), error=None, category=None, response=None,
                      session=self.session)
        append_json(self.record_path, dict(record, pending=True))
        before_attempts = len(self.attempts)
        try:
            response = self.backend.complete(prompt, model, sample)
        except Exception as exc:
            record.update(error=type(exc).__name__, category=error_type(exc),
                          attempt_count=len(self.attempts) - before_attempts)
            append_json(self.record_path, record)
            self.records[call_id] = record
            raise
        else:
            if getattr(self.backend, 'hits', 0) > old_hits:
                self.response_hits.append(call_id)
                raise EvidenceError('response cache has no originating logical record or attempt evidence')
            record['response'] = asdict(response)
            record['attempt_count'] = len(self.attempts) - before_attempts
            append_json(self.record_path, record)
            self.records[call_id] = record
            return response

    def provider_complete(self, prompt, model, sample=0):
        call_id = self.context['call_id']
        stop, failures = threading.Event(), []

        def check():
            try:
                data = ollama('/api/ps', timeout=5)
                try:
                    reading = check_residency(data, model.name.split('/', 1)[1], model.num_ctx)
                except ValueError as exc:
                    raise ResidencyError('GPU residency failed; measured run invalid') from exc
                append_json(self.directory / f'gpu-{self.namespace}-{self.phase}.jsonl',
                            dict(session=self.session, call_id=call_id, at=self.clock(), reading=reading),
                            durable=False)
            except BaseException as exc:
                failures.append(exc)

        def watch():
            while not stop.wait(1.0):
                check()

        thread = None
        if self.monitor:
            check()
            if failures:
                if isinstance(failures[0], EvidenceError):
                    raise failures[0]
                raise EvidenceError('GPU residency evidence unavailable; operator must check the server '
                                    'and rerun this phase') from failures[0]
            thread = threading.Thread(target=watch, daemon=True)
            thread.start()
        try:
            return self.raw.complete(prompt, model, sample)
        finally:
            if thread:
                stop.set()
                thread.join()
                check()
                if failures:
                    if isinstance(failures[0], EvidenceError):
                        raise failures[0]
                    raise EvidenceError('GPU residency evidence unavailable; operator must check the server '
                                        'and rerun this phase') from failures[0]

    def start(self, arm):
        # Empty state is established before the timer; the first load is inside it.
        self.stage(None)
        self.event('timer_start')
        self.started_at = datetime.now(timezone.utc).isoformat()
        started = self.clock()
        self.progress[arm] = [started, 0]
        if arm == 'B5':
            self.progress['B3'] = [started, 0]
        return started, len(self.call_ids), len(self.node_hits), len(self.response_hits)

    def finish(self, arm, start, rows, *, persist=True, unload_model=True):
        if unload_model:
            self.stage(None)
        ended = self.clock()
        self.event('timer_stop')
        seconds = ended - start[0]
        ids = set(self.call_ids[start[1]:])
        # Completed outcomes can be replayed without invoking the backend at all.
        for row in rows:
            ids.update(row.get('call_ids', []))
        attempts = [r for r in self.attempts if r['call_id'] in ids]
        categories = Counter(e for r in rows for e in set(r['errors']))
        summary = dict(arm=arm, questions=len(rows), correct=sum(r['score'] for r in rows),
                       models_used=list(dict.fromkeys(self.records[i]['model'] for i in sorted(ids))),
                       agent_error_questions=sum(bool(r['errors']) for r in rows),
                       errors={e: categories[e] for e in ERRORS}, call_ids=sorted(ids), logical_calls=len(ids),
                       provider_attempts=len(attempts),
                       new_provider_attempts=sum(r['session'] == self.session for r in attempts),
                       known_input_tokens=sum(r['input_tokens'] or 0 for r in attempts),
                       known_output_tokens=sum(r['output_tokens'] or 0 for r in attempts),
                       unavailable_usage=sum(r['input_tokens'] is None or r['output_tokens'] is None for r in attempts),
                       provider_seconds=sum(r['attempt_seconds'] for r in attempts),
                       retry_wait_seconds=sum(r['retry_wait_seconds'] for r in attempts),
                       node_cache_hits=len(self.node_hits) - start[2],
                       response_cache_hits=len(self.response_hits) - start[3],
                       wall_seconds=seconds, batched_wall_seconds_per_question=seconds / len(rows),
                       blank_answers=sum(not r['answer'].strip() for r in rows),
                       fresh=not any(i in self.replayed for i in ids) and
                       not any(r['session'] != self.session for r in rows),
                       session=self.session, role_limits=role_limits(attempts))
        summary.update(started_at=self.started_at, ended_at=datetime.now(timezone.utc).isoformat(),
                       session_wall_seconds=seconds,
                       prior_sessions=[s for s in self.previous_sessions if s['arm'] == arm])
        self.summaries[arm] = summary
        if persist:
            append_json(self.sessions_path, summary)
        return summary

    def save(self, arm, task, answer, errors, ids):
        row = dict(arm=arm, question=task['id'], answer=answer,
                   score=0.0 if errors else numeric_match(answer, task['reference']),
                   errors=errors, call_ids=sorted(set(ids)), session=self.session)
        append_json(self.outcomes_path, row)
        self.outcomes[arm, task['id']] = row
        self.event('save')
        if arm in self.progress:
            self.progress[arm][1] += 1
            if self.progress[arm][1] == 10:
                elapsed = self.clock() - self.progress[arm][0]
                print(f'{arm}: first-ten provisional remaining ETA '
                      f'{elapsed / 10 * max(0, len(self.tasks) - 10):.1f}s; full-50 gate still required.', flush=True)
        return row

    def graph_question(self, arm, task, g, roles, models, sample, cache=None, prior_ids=()):
        old = None if self.replay_only else self.outcomes.get((arm, task['id']))
        if old:
            return old
        self.context, self.role_table = dict(arm=arm, question=task['id']), roles
        evaluator([Task(task['prompt'], task['reference'])], self, models, roles)
        before = len(self.call_ids)
        try:
            result = run_genome(g, Task(task['prompt'], task['reference']), self, models, roles,
                                sample, node_cache=cache, max_workers=1)
            answer, errors = result.answer, []
        except AgentError as exc:
            answer, errors = '', [error_type(exc)]
        row = self.save(arm, task, answer, errors, [*prior_ids, *self.call_ids[before:]])
        return row

    def graph_arm(self, arm, base):
        g, roles, models = arm_spec(arm, self.models, base)
        start = self.start(arm)
        self.stage(models[0])
        rows = [self.graph_question(arm, t, g, roles, models, BASES.get(arm, 0)) for t in self.tasks]
        self.finish(arm, start, rows)
        return rows

    def votes(self, base, include_five=True):
        start = self.start('B5' if include_five else 'B3')
        self.stage(self.models[base])
        roles = PRESETS['solo']['roles']
        rows = {}
        for arm, k in [('B3', 3)] + ([('B5', 5)] if include_five else []):
            rows[arm] = []
            for task in self.tasks:
                old = None if self.replay_only else self.outcomes.get((arm, task['id']))
                if old:
                    rows[arm].append(old)
                    continue
                self.context, self.role_table = dict(arm='B', question=task['id']), roles
                before = len(self.call_ids)
                ev = evaluator([Task(task['prompt'], task['reference'])], self, [self.models[base]], roles)
                try:
                    result = majority_vote_detail(ev, 0, k, sample_base=100, vote_key=numeric_key)[0]
                    answer, errors = result.answer, []
                except Exception as exc:
                    answer, errors = '', [error_type(exc)]
                rows[arm].append(self.save(arm, task, answer, errors, self.call_ids[before:]))
            self.finish(arm, start, rows[arm], unload_model=arm == 'B5' or not include_five)
        return rows

    def mixed(self):
        g, roles, models = arm_spec('E', self.models, 0)
        start = self.start('E')
        cache, failed, origin = {}, {}, {}
        for node in range(3):
            self.stage(models[g.models[node]])
            prefix = solver_prefix(g, node)
            for t in self.tasks:
                if t['id'] in failed or (not self.replay_only and ('E', t['id']) in self.outcomes):
                    continue
                self.context, self.role_table = dict(arm='E', question=t['id']), roles
                before = len(self.call_ids)
                try:
                    run_genome(prefix, Task(t['prompt'], t['reference']), self, models, roles,
                               400, node_cache=cache, max_workers=1)
                except AgentError as exc:
                    failed[t['id']] = [error_type(exc)]
                origin.setdefault(t['id'], []).extend(self.call_ids[before:])
        self.stage(models[3])
        rows = []
        for t in self.tasks:
            old = None if self.replay_only else self.outcomes.get(('E', t['id']))
            if old:
                rows.append(old)
            elif t['id'] in failed:
                rows.append(self.save('E', t, '', failed[t['id']], origin[t['id']]))
            else:
                # Assert real executor node identities, independent of response caching.
                for node in range(3):
                    prompt = f"{roles[g.roles[node]]}\n\nTask: {t['prompt']}\n"
                    if (node, models[g.models[node]], 400, prompt) not in cache:
                        raise EvidenceError('E solver node-cache identity mismatch')
                    self.node_hits.append(dict(question=t['id'], node=node, origin=origin[t['id']][node]))
                before = len(self.call_ids)
                row = self.graph_question('E', t, g, roles, models, 400, cache, origin[t['id']])
                new = self.call_ids[before:]
                if any(self.records[c]['node'] != 3 for c in new):
                    raise EvidenceError('unexpected solver provider call during E assembly')
                rows.append(row)
        append_json(self.log_directory / f'node-hits-{self.namespace}-{self.phase}.jsonl',
                    dict(session=self.session, hits=self.node_hits[start[2]:]))
        self.finish('E', start, rows)
        return rows

    def execute(self, arms, base):
        rows = {}
        for arm in arms:
            if arm in rows:
                continue
            if arm in ('B3', 'B5'):
                votes = self.votes(base, include_five='B5' in arms)
                rows.update({k: v for k, v in votes.items() if k in arms})
            elif arm == 'E':
                rows[arm] = self.mixed()
            else:
                rows[arm] = self.graph_arm(arm, base)
        return rows


def role_limits(attempts):
    roles = {}
    # Per logical call: final accepted reply, including nonempty output-limit finishes.
    for a in attempts:
        if a['attempt'] == a['attempt_count']:
            counts = roles.setdefault(a['role'], dict(calls=0, output_limit=0))
            counts['calls'] += 1
            counts['output_limit'] += a['finish_reason'] == 'length' and a['error_class'] != 'PromptTooLong'
    for counts in roles.values():
        counts['share'] = counts['output_limit'] / counts['calls']
    return roles


def comparisons(rows, *, a_best=False):
    """Exploratory paired bootstrap; Holm exact paired tests gate adjusted intervals.

    Exact two-sided sign randomization of discordant binary pairs supplies valid p
    values even when a percentile bootstrap degenerates. The Holm step-down interval
    uses the same rank's alpha; both its positive lower bound and Holm rejection are
    required. No development comparison is a confirmatory benchmark claim.
    """
    family = []
    for arm in ('B3', 'B5', 'C', 'D', 'E'):
        comparator = 'A-best' if arm == 'E' and a_best else 'A'
        if arm not in rows or comparator not in rows:
            continue
        a, b = rows[arm], rows[comparator]
        if [r['question'] for r in a] != [r['question'] for r in b]:
            raise ValueError('paired comparisons require identical question order')
        x, y = [r['score'] for r in a], [r['score'] for r in b]
        wins = sum(i > j for i, j in zip(x, y))
        losses = sum(i < j for i, j in zip(x, y))
        n = wins + losses
        p = min(1.0, 2 * sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / 2**n)
        family.append(dict(arm=arm, comparator=comparator, exploratory_ci=paired_bootstrap(x, y), p=p))
    stopped, previous = False, 0.0
    for rank, item in enumerate(sorted(family, key=lambda r: r['p'])):
        remaining = len(family) - rank
        previous = max(previous, min(1.0, remaining * item['p']))
        item['holm_p'] = previous
        level = 1 - 0.05 / remaining
        x = [r['score'] for r in rows[item['arm']]]
        y = [r['score'] for r in rows[item['comparator']]]
        item['holm_step_interval'] = paired_bootstrap(x, y, level=level, n_boot=10000)
        item['interval_level'] = level
        stopped = stopped or item['p'] > 0.05 / remaining
        item['supports_improvement'] = not stopped and item['holm_step_interval'][1] > 0
    exploratory = []
    vote = 'B5' if 'B5' in rows else 'B3'
    if vote in rows:
        for arm in rows:
            if arm != vote:
                exploratory.append(dict(arm=arm, comparator=vote,
                                        exploratory_ci=paired_bootstrap([r['score'] for r in rows[arm]],
                                                                        [r['score'] for r in rows[vote]])))
    return family, exploratory


def report(directory, rows, summaries, metadata):
    family, exploratory = comparisons(rows, a_best='A-best' in rows)
    ids = {c for s in summaries.values() for c in s['call_ids']}
    experiment_ids = set(ids)
    log_paths = {metadata['calls']} if metadata.get('calls') else set()
    for candidate in metadata.get('selection_runs', []):
        experiment_ids.update(candidate['summary']['call_ids'])
        log_paths.add(candidate['calls'])
    attempts = {(a['call_id'], a['attempt']): a for path in log_paths for a in read_jsonl(path)}
    experiment = dict(unique_logical_calls=len(experiment_ids), provider_attempts=len(attempts),
                      known_input_tokens=sum(a['input_tokens'] or 0 for a in attempts.values()),
                      known_output_tokens=sum(a['output_tokens'] or 0 for a in attempts.values()),
                      unavailable_usage=sum(a['input_tokens'] is None or a['output_tokens'] is None
                                            for a in attempts.values()),
                      excludes='calibration, base-fit probes, smoke, and replay; these have separate phase logs')
    testing = metadata.get('identity', {}).get('split') == 'test'
    headline = 'Approved test split.' if testing else 'Development evidence only.'
    if testing:
        if metadata.get('resumed'):
            headline += ' This run was resumed. Its wall times are not continuous.'
        if 'B5' not in rows:
            headline += ' B5 omitted, using B3 for vote comparisons.'
        count = len(rows['A'])
        if count < 200:
            headline += f' Test count reduced from 200 to {count}.'
    payload = dict(metadata=metadata, scorer='numeric_match', vote_key='numeric_key', rows=rows,
                   summaries=summaries, family=family, exploratory_vs_vote=exploratory,
                   unique_logical_calls=len(ids), experiment_totals=experiment,
                   headline=headline)
    save_json(Path(directory) / 'results.json', payload)
    split = 'test' if testing else 'development'
    lines = [f'# GSM8K {split} accuracy–cost table', '', payload['headline'], '',
             'Scorer: `numeric_match`; vote key: `numeric_key`.', '',
             'GSM8K contamination may inflate absolute scores. At 80% accuracy, 200 questions give about ±5.5 points.',
             'Intervals here use the actual number of tasks. All failures remain in the denominator.',
             'Wall seconds/question is a batched average, not interactive latency.', '',
             '| Arm | Models used | Correct / N | Accuracy (95% CI) | Logical calls | Attempts | Known tokens in/out | '
             'Missing usage | Provider s | Retry s | Wall s | Batched s/question | Node / response hits |',
             '|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for arm, rs in rows.items():
        s = summaries[arm]
        mean, lo, hi = bootstrap_ci([r['score'] for r in rs])
        lines.append(f"| {arm} | {', '.join(s['models_used'])} | "
                     f"{s['correct']:g}/{len(rs)} | {mean:.3f} [{lo:.3f}, {hi:.3f}] | "
                     f"{s['logical_calls']} | {s['provider_attempts']} | "
                     f"{s['known_input_tokens']}/{s['known_output_tokens']} | {s['unavailable_usage']} | "
                     f"{s['provider_seconds']:.2f} | {s['retry_wait_seconds']:.2f} | {s['wall_seconds']:.2f} | "
                     f"{s['batched_wall_seconds_per_question']:.2f} | "
                     f"{s['node_cache_hits']}/{s['response_cache_hits']} |")
    lines += ['', '| Arm | Agent-error questions | PromptTooLong | ThinkingExhausted | '
              'EmptyResponse | Timeout | Other |',
              '|---|---|---|---|---|---|---|']
    for arm, s in summaries.items():
        lines.append(f"| {arm} | {s['agent_error_questions']} | " +
                     ' | '.join(str(s['errors'][e]) for e in ERRORS) + ' |')
    if 'A-best' in rows:
        lines += ['', 'A is the selected base, not the best individual member. A-best is the highest-ranked member.']
    if metadata.get('selection_runs'):
        lines += ['', 'Selection work (A reuses its selected solo pass; do not add it twice):', '',
                  '| Roster entry | Correct / 50 | Agent errors | Attempts | Wall s |', '|---|---|---|---|---|']
        for candidate in metadata['selection_runs']:
            s = candidate['summary']
            lines.append(f"| {candidate['model'] + 1} | {s['correct']:g}/50 | {s['agent_error_questions']} | "
                         f"{s['provider_attempts']} | {s['wall_seconds']:.2f} |")
        lines += ['', f"Selection plus measured arms: {experiment['provider_attempts']} unique provider attempts; "
                  'B3/B5 and reused solo rows counted once.']
    lines += ['', '| Arm | Role | Output-limit finishes / logical calls | Share |', '|---|---|---|---|']
    for arm, summary in summaries.items():
        for role, counts in summary['role_limits'].items():
            lines.append(f"| {arm} | {role} | {counts['output_limit']}/{counts['calls']} | {counts['share']:.1%} |")
    lines += ['', 'Swarm versus single comparisons form one Holm family. Uncorrected intervals are exploratory.', '']
    for item in family:
        lo, hi = item['exploratory_ci'][1:]
        conclusion = 'no difference shown' if lo <= 0 <= hi else 'exploratory difference'
        headline = ('Holm-corrected evidence supports improvement' if item['supports_improvement']
                    else 'Holm-corrected evidence does not support improvement')
        lines.append(f"- {item['arm']} vs {item['comparator']}: {headline}; "
                     f"{item['exploratory_ci']}; {conclusion}; "
                     f"Holm p={item['holm_p']:.4g}, step interval={item['holm_step_interval']}.")
    for item in exploratory:
        lines.append(f"- {item['arm']} vs {item['comparator']} (exploratory): {item['exploratory_ci']}.")
    lines += ['', 'Projection is an upper bound: scaling development time also scales one-time loads.',
              'Replay costs and sessions are recorded separately; they do not establish fresh inference time.', '',
              '## Reproduction', '', '```json', json.dumps(metadata, indent=2, sort_keys=True), '```', '',
              'Per-role output-limit shares, full per-question rows, and call evidence paths are in results.json.']
    (Path(directory) / 'RESULTS.md').write_text('\n'.join(lines) + '\n')


def validate_fit(runner, max_tokens):
    """Only this receiving model's reported input count establishes prompt fit."""
    if not runner.attempts:
        return False
    for rec in runner.attempts:
        if rec['error_class'] == 'PromptTooLong':
            return False
        if rec['input_tokens'] is None:
            error = rec['error_class'] or ''
            if rec['reply'] is not None or (error != 'EmptyResponse' and 'timeout' not in error.lower()):
                return False
        else:
            model = next(m for m in runner.models if m.name == rec['model'])
            if rec['input_tokens'] + max_tokens + 256 > model.num_ctx:
                return False
    return True


def limit_exceeded(runners):
    return any(counts['share'] > 0.05 for runner in runners
               for summary in runner.summaries.values() for counts in summary['role_limits'].values())


def probe_fit(runner, rows, max_tokens):
    fits = validate_fit(runner, max_tokens)
    errors = {error for row in rows for error in row['errors']}
    if fits and errors and errors <= {'EmptyResponse', 'Timeout'}:
        raise EvidenceError('transient probe failure; operator must check the server and rerun this phase')
    return fits and not errors


def calibrate(args, tasks, models, raw, digests, code, dataset):
    """Real development workloads only; freeze per-model contexts before selection."""
    initial = [asdict(m) for m in models]
    probes = []
    save_json(Path(args.output) / 'calibration.json', dict(complete=False, probes=[]))
    decision_path = Path(args.output) / 'dev-decision.json'
    if decision_path.exists():
        old = json.loads(decision_path.read_text())
        old.update(complete=False, invalid='calibration restarted; repeat selection and timing')
        save_json(decision_path, old)
    for output_limit in ([512, 1024] if args.max_tokens == 512 else [1024]):
        raw.max_tokens = output_limit
        selected = list(models)
        runners = []
        raise_output_limit = False
        # Probe the third solver first (O3), without assuming any particular model name.
        for index in (2, 0, 1, 3):
            passed = False
            order = list(dict.fromkeys([models[index].num_ctx, 4096, 8192, 2048]))
            gpu_ceiling, prompt_floor = 8193, 0
            for context in order:
                if context >= gpu_ceiling or context <= prompt_floor:
                    continue  # GPU offload requires a smaller context, for every roster entry.
                selected[index] = replace(selected[index], num_ctx=context)
                ns, _ = namespace(selected, digests, raw, code, dataset)
                r = Runner(args.output, tasks, selected, raw, namespace=ns,
                           phase=f'calibrate-{uuid.uuid4().hex}', digests=digests, stage=live_stage, monitor=True)
                try:
                    if index == 3:
                        rows = r.mixed()
                    else:
                        # A solver's actual E role is calibrated, not just the solo instruction.
                        g, roles, ms = arm_spec('E', selected, 0)
                        start = r.start('probe')
                        r.stage(ms[index])
                        rows = [r.graph_question('probe', t, solver_prefix(g, index), roles, ms, 400) for t in tasks]
                        r.finish('probe', start, rows)
                    passed = probe_fit(r, rows, output_limit)
                    if not validate_fit(r, output_limit):
                        prompt_floor = max(prompt_floor, context)
                    raise_output_limit = output_limit == 512 and limit_exceeded([r])
                    probes.append(dict(model=index, context=context, passed=passed, calls=str(r.log_path),
                                       outcomes=str(r.outcomes_path)))
                    if passed:
                        runners.append(r)
                except (ValueError, ResidencyError) as exc:
                    # Failed residency is calibration evidence, never an accepted measurement.
                    probes.append(dict(model=index, context=context, passed=False, failure=type(exc).__name__))
                    passed = False
                    gpu_ceiling = context
                finally:
                    primary_error = sys.exc_info()[1]
                    try:
                        unload()
                    except (Exception, EvidenceError):
                        # A server outage during cleanup must not hide the watcher failure.
                        if not isinstance(primary_error, EvidenceError):
                            raise
                if raise_output_limit:
                    break  # Recalibrate at 1024 even if thinking consumed every reply.
                if passed:
                    break
                if index == 2 and context == 2048 and gpu_ceiling < 8193:
                    save_json(Path(args.output) / 'calibration.json', dict(complete=False, probes=probes,
                              action='Stop for Ryan: replace roster entry 3 with a smaller non-thinking model.'))
                    raise ValueError('roster entry 3 failed GPU fit; stop for Ryan before replacing the roster')
            if raise_output_limit:
                break
            if not passed:
                raise ValueError('no context passes real-prompt fit and GPU checks; stop for Ryan')
        if raise_output_limit:
            continue
        ns, facts = namespace(selected, digests, raw, code, dataset)
        result = dict(complete=True, services=getattr(args, 'services', None),
                      models=[asdict(m) for m in selected], source_models=initial,
                      max_tokens=output_limit, namespace=ns, identity=facts, harness_commit=code['harness_commit'],
                      probes=probes, role_limits=[role_limits(r.attempts) for r in runners],
                      selected_base_roles_checked=False,
                      output_limit_still_high=limit_exceeded(runners))
        save_json(Path(args.output) / 'calibration.json', result)
        return result
    raise ValueError('calibration incomplete')


def matching_decision(path, ns, *, complete=False):
    return validate_decision(Path(path).read_bytes(), ns, complete=complete)


def validate_decision(data, ns, *, complete):
    d = json.loads(data)
    required = {'identity', 'selection', 'selection_runs', 'development_ids', 'max_tokens', 'namespace'}
    if (d.get('namespace') != ns or not required <= d.keys() or d.get('invalid')
            or d.get('selection', {}).get('base') not in range(4)
            or len(d.get('selection_runs', [])) != 4 or (complete and d.get('complete') is not True)):
        raise ValueError('missing, incomplete, or stale development decision')
    try:
        ids = d['development_ids']
        selection = d['selection']
        valid = (len(ids) == len(set(ids)) == 50 and digest(d['identity']) == ns
                 and rank_models(selection['scores'], selection['errors'], selection['eligible']) == selection)
        for i, candidate in enumerate(d['selection_runs']):
            rows, summary = candidate['rows'], candidate['summary']
            valid = valid and (candidate['model'] == i and [r['question'] for r in rows] == ids
                               and sum(r['score'] for r in rows) == selection['scores'][i]
                               and sum(bool(r['errors']) for r in rows) == selection['errors'][i]
                               and summary['fresh'] and summary['questions'] == 50
                               and all(Path(candidate[k]).is_file()
                                       for k in ('calls', 'records', 'outcomes', 'sessions')))
        if complete:
            valid = valid and (d['gpu_passed'] is True and d['cache_passed'] is True
                               and d['owner_review_required'] is True
                               and set(('A', 'B3', 'B5', 'C', 'D', 'E')) <= d['timing'].keys()
                               and (not selection.get('a_best') or 'A-best' in d['timing'])
                               and d['projection'] == feasibility({a: s['wall_seconds']
                                                                  for a, s in d['timing'].items()}))
    except (KeyError, TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError('missing, incomplete, or stale development decision evidence')
    return d


def approved_decision(path, ns, approval, services):
    if not approval:
        raise ValueError('missing --owner-approved-decision')
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError('missing or unreadable development decision') from exc
    decision = validate_decision(data, ns, complete=True)
    sha = hashlib.sha256(data).hexdigest()
    if approval != sha:
        raise ValueError('--owner-approved-decision differs from development decision SHA-256')
    services['decision_sha256'] = sha
    return decision


def admission(split, attended, system):
    invocation = system.env.get('INVOCATION_ID')
    unit = supervise.UNIT
    inside = invocation and system.cgroup('self').strip().endswith('/' + unit)
    if split == 'dev' and not inside:
        if not attended:
            raise ValueError('attended development requires --attended-services-stopped')
        return dict(mechanism='operator_attestation', attended=True,
                    operator_attestation='Colibri and voice typing stopped; Ryan not dictating',
                    restoration='operator must restore and verify after this command, including errors')
    if not invocation:
        raise ValueError('missing INVOCATION_ID')
    if not inside:
        raise ValueError('wrong benchmark cgroup')
    props = supervise.properties(system, unit, 'ActiveState', 'InvocationID', 'ExecStopPost', 'RuntimeMaxUSec')
    if props.get('ActiveState') != 'active':
        raise ValueError('supervisor ActiveState is not active')
    if props.get('InvocationID') != invocation:
        raise ValueError('supervisor InvocationID mismatch')
    if not props.get('ExecStopPost', '').strip():
        raise ValueError('supervisor missing ExecStopPost')
    limit = props.get('RuntimeMaxUSec', '').strip()
    if split == 'test' and (not re.fullmatch(r'(?:[0-9.]+(?:y|month|w|d|h|min|m?s|us|µs)? *)+', limit)
                            or not re.search('[1-9]', limit) or limit == '18446744073709551615'):
        raise ValueError('test requires finite RuntimeMaxUSec')
    try:
        state = json.loads(supervise.state_path(system).read_bytes())
    except (OSError, KeyError, ValueError) as exc:
        raise ValueError('missing or unreadable supervisor state') from exc
    if not isinstance(state, dict) or state.get('INVOCATION_ID') != invocation:
        raise ValueError('state INVOCATION_ID mismatch')
    if state.get('status') != 'stopped-verified':
        raise ValueError('state status is not stopped-verified')
    if any(supervise.voice(system)):
        raise ValueError('voice typing still running')
    if supervise.colibri(system) not in supervise.OFF:
        raise ValueError('Colibri still running')
    return dict(mechanism='supervisor', unit=unit, invocation_id=invocation, decision_sha256=None)


def runner_args(argv, description=None):
    p = argparse.ArgumentParser(description=description, allow_abbrev=False)
    p.add_argument('--phase', choices=['smoke', 'calibrate', 'select', 'time', 'replay'])
    p.add_argument('--split', choices=['dev', 'test'], default='dev')
    p.add_argument('--tasks', type=Path, default=ROOT / 'benchmarks/gsm8k' / 'tasks.jsonl')
    p.add_argument('--models-file', default=str(ROOT / 'docs/benchmark/models.mixed.json'))
    p.add_argument('--output', type=Path, default=ROOT / 'benchmarks/gsm8k')
    p.add_argument('--arms')
    p.add_argument('--limit', type=int)
    p.add_argument('--parallel', type=int, default=1)
    p.add_argument('--max-tokens', type=int, choices=[512, 1024], default=512)
    p.add_argument('--budget-usd', type=float, default=0)
    p.add_argument('--env-file', help=argparse.SUPPRESS)
    p.add_argument('--attended-services-stopped', action='store_true',
                   help='operator attests Ryan is not dictating and Colibri/voice typing are stopped')
    p.add_argument('--owner-approved-decision', metavar='SHA256')
    args = p.parse_args(argv)
    if args.parallel != 1:
        p.error('measured benchmark requires --parallel 1')
    if args.split == 'test':
        if any(value is not None for value in (args.phase, args.arms, args.limit)):
            p.error('test uses the frozen arms and count; no development phases or overrides')
        return args
    if args.phase is None:
        args.phase = 'smoke'
    if args.arms is None:
        args.arms = DEFAULT_ARMS
    if args.limit is not None and args.limit < 1:
        p.error('--limit must be positive')
    arms = args.arms.split(',')
    if not arms or any(a not in ('A', 'B3', 'B5', 'C', 'D', 'E') for a in arms) or len(set(arms)) != len(arms):
        p.error('arms must be a unique subset of A,B3,B5,C,D,E')
    return args


def main(argv=None, *, system=None):
    args = runner_args(argv, __doc__)
    try:
        services = admission(args.split, args.attended_services_stopped, system or supervise.System())
    except (ValueError, OSError, KeyError) as exc:
        print(f'Benchmark admission refused: {exc}', file=sys.stderr)
        return 2
    testing = args.split == 'test'
    arms = (DEFAULT_ARMS if testing else args.arms).split(',')
    official = testing or args.phase != 'smoke'
    args.output.mkdir(parents=True, exist_ok=True)
    try:
        # Gate before constructing LiteLLM as well as after its routing globals are frozen.
        local_only([], None, env_file=args.env_file)
        entries = resolve_mixed_models(models_file=args.models_file)
        models = [ModelSpec(price_in=0, price_out=0, **{k: v for k, v in e.items()
                                                     if k not in ('price_in', 'price_out')}) for e in entries]
        # Keep supplied prices: a positive budget must never override the local-only restriction.
        models = [replace(m, price_in=e.get('price_in', 0), price_out=e.get('price_out', 0))
                  for m, e in zip(models, entries)]
        raw = APIBackend(api_base='http://localhost:11434', max_tokens=args.max_tokens, temperature=0.7, **RETRY)
        local_only(models, raw)
        code = code_identity()
        services['supervisor_blob'] = code['supervisor_blob']
        task_bytes = args.tasks.read_bytes()
        frozen = [json.loads(line) for line in task_bytes.splitlines() if line.strip()]
        tasks = development_tasks(frozen, args.limit)
        if official and (len(tasks) != 50 or Counter(t['split'] for t in tasks) != {'search': 30, 'select': 20}):
            raise ValueError('official development phases require exactly 30 search + 20 select tasks')
        dataset = dict(sha256=hashlib.sha256(task_bytes).hexdigest(),
                       metadata=json.loads(args.tasks.with_name('dataset.json').read_text()),
                       development_ids=[t['id'] for t in tasks])
        if dataset['metadata'].get('tasks_sha256') != dataset['sha256']:
            raise ValueError('dataset checksum does not match frozen sampling metadata')
        tags = ollama('/api/tags')['models']
        digests = []
        for m in models:
            matches = [x['digest'] for x in tags if x['name'] == m.name.split('/', 1)[1]]
            if len(matches) != 1 or not re.fullmatch(r'(sha256:)?[0-9a-f]{64}', matches[0]):
                raise ValueError('missing full model digest')
            digests.append(matches[0])
        if args.phase == 'calibrate':
            args.services = services
            calibrate(args, tasks, models, raw, digests, code, dataset)
            print('Calibration saved. Run selection; selected-base C/D fit is checked there.')
            return 0
        if official:
            calibration = json.loads((args.output / 'calibration.json').read_text())
            if not calibration.get('complete') or calibration['source_models'] != [asdict(m) for m in models]:
                raise ValueError('missing or stale calibration; recalibrate')
            models = [ModelSpec(**m) for m in calibration['models']]
            raw.max_tokens = calibration['max_tokens']
        ns, facts = namespace(models, digests, raw, code, dataset)
        if official and calibration['namespace'] != ns:
            raise ValueError('calibration identity changed; recalibrate')
        metadata = dict(identity=facts, command=[sys.executable, *sys.argv] if argv is None else argv,
                        date=datetime.now(timezone.utc).isoformat(), harness_commit=code['harness_commit'],
                        models=[asdict(m) for m in models], effective_endpoints=[raw._api_base(m) for m in models],
                        services=services, max_tokens=raw.max_tokens, temperature=0.7, **RETRY)
        decision_path = args.output / 'dev-decision.json'

        if testing:
            decision = approved_decision(decision_path, ns, args.owner_approved_decision, services)
            selection, projection = decision['selection'], decision['projection']
            if projection['stop_for_owner']:
                raise ValueError('projected test exceeds 12 hours; stop for Ryan')
            count = projection['test_count']
            tasks = [t for t in frozen if t['split'] == 'test'][:count]
            if len(tasks) != count or any(not t.get('prompt') or not t.get('reference') for t in tasks):
                raise ValueError('incomplete frozen test set')
            if projection['vote_arm'] == 'B3':
                arms.remove('B5')
            ns, facts = namespace(models, digests, raw, code, dataset, split='test')
            directory = args.output / 'test'
            directory.mkdir(parents=True, exist_ok=True)
            r = Runner(directory, tasks, models, raw, namespace=ns, phase='test',
                       digests=digests, stage=live_stage, monitor=True)
            rows = r.execute(arms, selection['base'])
            if selection['a_best']:
                rows['A-best'] = r.graph_arm('A-best', selection['best'])
            fits = validate_fit(r, raw.max_tokens)
            exceeded = limit_exceeded([r])
            if not fits:
                print('Warning: test prompts failed the context fit check.', file=sys.stderr)
            if exceeded:
                print('Warning: test output-limit finishes exceeded 5%.', file=sys.stderr)
            metadata.update(identity=facts, selection=selection, projection=projection,
                            resumed=any(not s['fresh'] for s in r.summaries.values()),
                            fit_passed=fits, limit_exceeded=exceeded, calls=str(r.log_path),
                            records=str(r.record_path), outcomes=str(r.outcomes_path), sessions=str(r.sessions_path),
                            gpu=str(directory / f'gpu-{ns}-test.jsonl'))
            metadata['node-hits'] = str(directory / f'node-hits-{ns}-test.jsonl')
            report(directory, rows, r.summaries, metadata)
            return 0

        def make(phase):
            return Runner(args.output, tasks, models, raw, namespace=ns, phase=phase,
                          digests=digests, stage=live_stage, monitor=True, replay_only=args.phase == 'replay')

        if args.phase == 'select':
            runs, scores, errors = [], [], []
            decision = dict(metadata, namespace=ns, identity=facts, complete=False, selection={},
                            selection_runs=runs, development_ids=[t['id'] for t in tasks],
                            supporting_calibration=str(args.output / 'calibration.json'))
            save_json(decision_path, decision)
            for i in range(4):
                r = make(f'select-{i}')
                rows = r.graph_arm('A', i)
                s = r.summaries['A']
                if not s['fresh'] or not validate_fit(r, raw.max_tokens):
                    raise ValueError('selection needs fresh continuous runs with passing prompt fit')
                runs.append(dict(model=i, rows=rows, summary=s, calls=str(r.log_path), records=str(r.record_path),
                                 outcomes=str(r.outcomes_path), sessions=str(r.sessions_path)))
                scores.append(sum(x['score'] for x in rows))
                errors.append(sum(bool(x['errors']) for x in rows))
                decision['selection'].update(scores=scores, errors=errors)
                save_json(decision_path, decision)
                if raw.max_tokens == 512 and limit_exceeded([r]):
                    raise ValueError('role output-limit share exceeds 5%; recalibrate with --max-tokens 1024')
            eligible, fits = [True] * 4, []
            while True:
                selection = rank_models(scores, errors, eligible)
                candidate = selection['base']
                original = models[candidate]
                passed = False
                contexts = list(dict.fromkeys([original.num_ctx, 8192, 4096, 2048]))
                gpu_ceiling, prompt_floor = 8193, 0
                for context in contexts:
                    if context >= gpu_ceiling or context <= prompt_floor:
                        continue
                    if context < original.num_ctx:
                        raise ValueError('base-fit would lower context; full recalibration required before selection')
                    models[candidate] = replace(original, num_ctx=context)
                    probe_ns, _ = namespace(models, digests, raw, code, dataset)
                    r = Runner(args.output, tasks, models, raw, namespace=probe_ns,
                               phase=f'base-fit-{candidate}-{uuid.uuid4().hex}', digests=digests,
                               stage=live_stage, monitor=True)
                    try:
                        rows = r.execute(['C', 'D'], candidate)
                        passed = probe_fit(r, [x for rs in rows.values() for x in rs], raw.max_tokens)
                        if not validate_fit(r, raw.max_tokens):
                            prompt_floor = max(prompt_floor, context)
                    except ResidencyError:
                        fits.append(dict(model=candidate, context=context, calls=str(r.log_path),
                                         role_limits=role_limits(r.attempts), fit=False, failure='ResidencyError'))
                        passed = False
                        gpu_ceiling = context
                        if context <= original.num_ctx:
                            break
                        continue
                    except ValueError:
                        passed = False
                        gpu_ceiling = context
                    fits.append(dict(model=candidate, context=context, calls=str(r.log_path),
                                     role_limits=role_limits(r.attempts), fit=passed))
                    if raw.max_tokens == 512 and limit_exceeded([r]):
                        raise ValueError('base role output-limit share exceeds 5%; recalibrate with --max-tokens 1024')
                    if passed:
                        break
                if passed and context != original.num_ctx:
                    # A context change invalidates all solo rankings and affected measurements.
                    revised_ns, revised_facts = namespace(models, digests, raw, code, dataset)
                    calibration.update(models=[asdict(m) for m in models], namespace=revised_ns,
                                       identity=revised_facts, base_fit=fits)
                    save_json(args.output / 'calibration.json', calibration)
                    decision.update(invalid='base context changed; repeat selection under the new namespace',
                                    base_fit=fits)
                    save_json(decision_path, decision)
                    raise ValueError(decision['invalid'])
                models[candidate] = original
                if passed:
                    break
                eligible[candidate] = False
            decision = dict(metadata, namespace=ns, identity=facts, complete=False, selection=selection,
                            selection_runs=runs, base_fit=fits, development_ids=[t['id'] for t in tasks],
                            supporting_calibration=str(args.output / 'calibration.json'))
            save_json(decision_path, decision)
            print('Selection saved; run --phase time for fresh B/C/D/E measurements.')
            return 0
        if args.phase in ('time', 'replay'):
            decision = matching_decision(decision_path, ns, complete=args.phase == 'replay')
            base = decision['selection']['base']
            measured_arms = [a for a in arms if a != 'A']
            r = make('time')
            rows = r.execute(measured_arms, base)
            solo = decision['selection_runs'][base]
            rows['A'], r.summaries['A'] = solo['rows'], solo['summary']
            if decision['selection']['a_best']:
                best = decision['selection_runs'][decision['selection']['best']]
                rows['A-best'] = [{**row, 'arm': 'A-best'} for row in best['rows']]
                r.summaries['A-best'] = {**best['summary'], 'arm': 'A-best'}
            if args.phase == 'replay':
                for arm, candidate in [('A', base)] + (
                        [('A-best', decision['selection']['best'])] if 'A-best' in rows else []):
                    replay = make(f'select-{candidate}')
                    replay.graph_arm('A', candidate)
                    r.summaries[arm] = {**replay.summaries['A'], 'arm': arm}
            metadata.update(selection=decision['selection'], calls=str(r.log_path), outcomes=str(r.outcomes_path),
                            sessions=str(r.sessions_path), selection_runs=decision['selection_runs'])
            report_dir = args.output / 'replay' if args.phase == 'replay' else args.output
            report_dir.mkdir(parents=True, exist_ok=True)
            report(report_dir, rows, r.summaries, metadata)
            if args.phase == 'replay':
                if any(s['new_provider_attempts'] for a, s in r.summaries.items() if a not in ('A', 'A-best')):
                    raise EvidenceError('replay unexpectedly made provider attempts')
                print('Replay saved; its duration is not fresh inference cost.')
                return 0
            if raw.max_tokens == 512 and limit_exceeded([r]):
                decision.update(complete=False, invalid='output limit needs 1024 and repeated calibration/selection')
                save_json(decision_path, decision)
                raise ValueError(decision['invalid'])
            if not validate_fit(r, raw.max_tokens):
                decision.update(complete=False, invalid='real development prompt does not fit with margin; recalibrate')
                save_json(decision_path, decision)
                raise ValueError(decision['invalid'])
            if any(not s['fresh'] for a, s in r.summaries.items() if a not in ('A', 'A-best')):
                raise ValueError('resumed/replayed wall time cannot establish continuous feasibility')
            if not set(('A', 'B3', 'B5', 'C', 'D', 'E')) <= rows.keys():
                raise ValueError('timing gate needs all five arms including both vote measurements')
            projection = feasibility({a: s['wall_seconds'] for a, s in r.summaries.items()})
            timing_evidence = dict(calls=str(r.log_path), records=str(r.record_path),
                                   outcomes=str(r.outcomes_path), sessions=str(r.sessions_path),
                                   gpu=str(r.directory / f'gpu-{ns}-time.jsonl'))
            timing_evidence['node-hits'] = str(r.directory / f'node-hits-{ns}-time.jsonl')
            decision.update(services=services, timing=r.summaries, timing_evidence=timing_evidence,
                            projection=projection, complete=True, gpu_passed=True,
                            cache_passed=True,  # mixed() asserts all three original identities before every judge.
                            owner_review_required=True,
                            test_execution='requires supervisor and owner-approved decision')
            save_json(decision_path, decision)
            print('Development decision saved. Stop for Ryan to review and approve its SHA-256.')
            return 0
        r = make('smoke')
        rows = r.execute(arms, 0)
        metadata.update(calls=str(r.log_path), outcomes=str(r.outcomes_path), sessions=str(r.sessions_path))
        smoke_dir = args.output / 'smoke'
        smoke_dir.mkdir(parents=True, exist_ok=True)
        report(smoke_dir, rows, r.summaries, metadata)
        if not validate_fit(r, raw.max_tokens):
            raise ValueError('smoke prompts need calibration with full output allowance plus margin')
        return 0
    except (EvidenceError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        # Never echo provider/network error text or environment values.
        message = str(exc) if isinstance(exc, (EvidenceError, ValueError)) else type(exc).__name__
        print(f'Benchmark stopped: {message}', file=sys.stderr)
        return 1
    finally:
        if services['mechanism'] == 'operator_attestation':
            print('Attended session ended: restore and verify Colibri/voice typing; report restoration to Ryan.',
                  file=sys.stderr)


if __name__ == '__main__':
    raise SystemExit(main())
