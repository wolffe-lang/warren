#!/usr/bin/env python3
"""The gate's step helpers, read out of tools/gate and run on two red steps.

Unset, the gate stops at its first red step. With WARREN_GATE_KEEP_GOING=1
(what a plant's hosted run sets) it runs every step, names each red one and
still ends red.
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def helpers():
    text = (ROOT / 'tools/gate').read_text()
    found = re.search(r'^export LC_ALL=.*?\n(.*?)^modules_run\(\)', text, re.M | re.S)
    assert found, 'tools/gate: no step helpers between the environment and modules_run'
    return found[1]


def run(steps, keep):
    env = dict(os.environ)
    env.pop('WARREN_GATE_KEEP_GOING', None)
    if keep:
        env['WARREN_GATE_KEEP_GOING'] = '1'
    with tempfile.TemporaryDirectory() as scratch:
        script = 'set -euo pipefail\nmkdir -p target/gate\n' + helpers() + steps
        done = subprocess.run(['bash', '-c', script], cwd=scratch, env=env, capture_output=True, text=True, timeout=60)
    # The seconds a step took are not this row's concern.
    return done.returncode, re.sub(r'secs=\d+', 'secs=N', done.stdout).splitlines()


RED = "step one bash -c 'exit 4'\nstep two bash -c 'echo FAIL two-broke; exit 3'\nstep three true\n"


def main():
    bad = 0

    def check(name, got, want):
        nonlocal bad
        if got == want:
            print(f'PASS gate-keep-going {name}')
        else:
            bad += 1
            print(f'FAIL gate-keep-going {name}: {got!r}, expected {want!r}')

    check('stops-at-first-red', run(RED, False), (4, ['START one', 'END one exit=4 secs=N']))
    check('lists-every-red', run(RED, True), (1, [
        'START one', 'END one exit=4 secs=N',
        'START two', 'FAIL two-broke', 'END two exit=3 secs=N',
        'START three', 'END three exit=0 secs=N',
        'RED-STEP one exit=4 secs=N', 'RED-STEP two exit=3 secs=N',
        'GATE-KEEP-GOING ends=3 red=2 gate-exit=1']))
    check('green-stays-green', run('step three true\n', True), (0, [
        'START three', 'END three exit=0 secs=N', 'GATE-KEEP-GOING ends=1 red=0 gate-exit=0']))
    check('failure-outside-a-step', run('step three true\nbash -c "exit 5"\n', True), (5, [
        'START three', 'END three exit=0 secs=N', 'GATE-KEEP-GOING ends=1 red=0 gate-exit=5']))
    return int(bool(bad))


if __name__ == '__main__':
    raise SystemExit(main())
