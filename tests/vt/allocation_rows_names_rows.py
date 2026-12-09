#!/usr/bin/env python3
"""allocation-rows-names-observation (warren#132): when one of allocation_rows.py's named observations fails, its
console says which observation failed and carries the child's own FAIL line, not only a constant message.

The row runs the real allocation_rows.py with a stand-in pane-slot probe whose first observation fails one named
row; the probes after it are never reached, so they are stand-ins that would refuse if they were."""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CHILD_FAIL = 'FAIL pane-slot-input-reserved planted: the input queue was not reserved'


def row():
    with tempfile.TemporaryDirectory(prefix='allocation-names-') as tmp:
        stand_in = Path(tmp) / 'pane-slot-probe'
        stand_in.write_text('#!/bin/sh\necho "MEASURE pane-slot input plain 1"\necho "%s"\nexit 1\n' % CHILD_FAIL)
        stand_in.chmod(0o755)
        never = Path(tmp) / 'never'
        never.write_text('#!/bin/sh\necho "FAIL stand-in reached"\nexit 2\n')
        never.chmod(0o755)
        argv = [sys.executable, '-I', str(ROOT / 'tests/vt/allocation_rows.py'), '--slot', str(stand_in)]
        for flag in ('life', 'compose', 'measure', 'wolf', 'lupin'):
            argv += ['--' + flag, str(never)]
        done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=120)
    console = done.stdout + done.stderr
    lines = console.splitlines()
    assert done.returncode == 1, 'allocation-rows exited %d, not 1' % done.returncode
    assert 'FAIL stand-in reached' not in console, 'a probe after the failed observation ran'
    named = [line for line in lines if line.startswith('FAIL allocation-rows ')]
    assert len(named) == 1, 'want one FAIL allocation-rows line, got %r' % named
    assert 'pane-slot-current-input' in named[0], 'the failure does not name its observation: %r' % named[0]
    assert any(line.endswith(CHILD_FAIL) for line in lines), "the child's FAIL line is not on the console"


def main():
    try:
        row()
    except Exception as error:  # a missing piece is a red row, by name
        print('FAIL allocation-rows-names-observation: %s: %s' % (type(error).__name__, str(error)[:300]), flush=True)
        return 1
    print('PASS allocation-rows-names-observation', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
