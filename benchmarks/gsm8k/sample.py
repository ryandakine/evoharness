#!/usr/bin/env python3
"""Freeze 250 GSM8K test questions with seed 0; the orchestrator runs the download.

Upstream: https://github.com/openai/grade-school-math (MIT).
--source accepts an already downloaded JSONL file, including offline test fixtures.
Existing outputs are refused so test ordering cannot be silently changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path
from urllib.request import urlopen

SOURCE = 'https://raw.githubusercontent.com/openai/grade-school-math/master/grade_school_math/data/test.jsonl'
LICENSE = 'https://raw.githubusercontent.com/openai/grade-school-math/master/LICENSE'


def sample(source: bytes, output: Path, *, source_name=SOURCE, license_text=None):
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in ('tasks.jsonl', 'dataset.json')):
        raise ValueError('frozen dataset exists; refusing to replace it')
    rows = [json.loads(line) for line in source.decode().splitlines() if line.strip()]
    if len(rows) < 250:
        raise ValueError('at least 250 source questions are required')
    selected = random.Random(0).sample(range(len(rows)), 250)
    tasks = []
    for i, index in enumerate(selected):
        row = rows[index]
        reference = row['answer'].rsplit('####', 1)[1].strip().replace(',', '')
        int(reference)  # GSM8K references must be integral; never copy solution reasoning.
        tasks.append(dict(id=f'gsm8k-test-{index}', split='search' if i < 30 else 'select' if i < 50 else 'test',
                          prompt=row['question'], reference=reference))
    raw = ''.join(json.dumps(t, ensure_ascii=False) + '\n' for t in tasks)
    (output / 'tasks.jsonl').write_text(raw, encoding='utf-8')
    metadata = dict(source=source_name, upstream=SOURCE, source_sha256=hashlib.sha256(source).hexdigest(),
                    license='MIT', license_url=LICENSE, seed=0, sampled=250,
                    splits={'search': 30, 'select': 20, 'test': 200},
                    tasks_sha256=hashlib.sha256(raw.encode()).hexdigest(), source_rows=len(rows),
                    reference_summary_split='dev',
                    max_reference=max(int(t['reference']) for t in tasks[:50]),
                    references_at_least_million=sum(int(t['reference']) >= 1_000_000 for t in tasks[:50]))
    if license_text is not None:
        (output / 'LICENSE.gsm8k').write_bytes(license_text)
        metadata['license_sha256'] = hashlib.sha256(license_text).hexdigest()
    (output / 'dataset.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(f"Development only: max(int(reference))={metadata['max_reference']}; "
          f"count >= 1e6={metadata['references_at_least_million']}")
    return tasks, metadata


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, help='local upstream JSONL; omit to download on the rig')
    p.add_argument('--output', type=Path, default=Path(__file__).resolve().parent)
    args = p.parse_args(argv)
    if args.source:
        sample(args.source.read_bytes(), args.output, source_name=str(args.source))
    else:
        with urlopen(SOURCE, timeout=120) as f:
            source = f.read()
        with urlopen(LICENSE, timeout=120) as f:
            license_text = f.read()
        sample(source, args.output, license_text=license_text)


if __name__ == '__main__':
    main()
