#!/usr/bin/env python3
"""feed-cpu-decision: tools/session/feed_cpu.py's pure parts (feed-cpu-vs-tmux, #138), held on cases at their limits.

The row's verdict: the held warren build at most 2.0 times tmux 3.4's CPU for the same pane output (#138's done-when),
and tmux and tmux again within 3% of each other, or there is no comparison. Beside it: the server's CPU read from a
/proc/<pid>/stat line, when a drive is over (its output written, then the server's CPU still for a second), and the
fixed text file the drive feeds. Every case prints one PASS or FAIL line; the row ends with its own and exits 1 on any
miss.

  feed_cpu_rows.py
"""
import hashlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'session'))
import feed_cpu as fc  # noqa: E402


def made(held=8.0, tmux=4.25, again=4.26, **more):
    f = {'warren': {'median': held, 'least': held, 'n': 11}, 'tmux': {'median': tmux, 'least': tmux, 'n': 11},
         'tmux-again': {'median': again, 'least': again, 'n': 11}}
    for name, value in more.items():
        f[name.replace('_', '-')] = {'median': value, 'least': value, 'n': 11}
    return f


def main():
    results = []

    def case(name, ok, detail):
        results.append((name, ok))
        print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail), flush=True)

    why = fc.judge(made(8.0), 'warren')
    case('holds-under-2', why == [], 'why=%s' % why)

    why = fc.judge(made(8.91, 4.25, 4.26), 'warren')
    case('ratio-past-2', len(why) == 1 and "times tmux's CPU, past 2.0" in why[0], 'why=%s' % why)

    why = fc.judge(made(8.0, 4.25, 4.39), 'warren')
    case('control-past-3', len(why) == 1 and 'so there is no comparison' in why[0], 'why=%s' % why)

    why = fc.judge(made(8.0, 4.25, 4.369), 'warren')
    case('control-inside-3', why == [], 'why=%s' % why)

    why = fc.judge(made(8.0, warren_old=12.75), 'warren')
    case('other-builds-measured', why == [], 'why=%s' % why)

    runs = [{'tool': 'tmux', 'status': 'ok', 'cpu_s': v} for v in (4.3, 4.2, 4.25)]
    runs += [{'tool': 'tmux', 'status': 'failed:no server'}, {'tool': 'warren', 'status': 'ok', 'cpu_s': 9.0}]
    f = fc.figures(runs)
    case('figures-from-runs', f['tmux'] == {'median': 4.25, 'least': 4.2, 'n': 3} and f['warren']['n'] == 1,
         'figures=%s' % f)

    line = '4242 (warren (srv) x) S 1 4242 4242 0 -1 4194560 900 0 0 0 731 158 12 9 20 0 3 0 5000 1 2 3'
    got = fc.stat_ticks(line)
    case('stat-ticks', got == 731 + 158, 'ticks=%s (utime 731 + stime 158, own only)' % got)

    samples = [(0.0, 5), (0.5, 5), (1.0, 5), (1.6, 5), (2.0, 9), (3.0, 40), (4.0, 80), (5.0, 90), (5.5, 91), (6.0, 91),
               (6.5, 91), (7.0, 91)]
    got = fc.settled(samples, done_at=5.0)
    case('settled-after-done', got == 10, 'index=%s (91 since t=5.5, still a second at t=6.5; the startup stall '
         'before done does not end the drive)' % got)

    samples = [(t / 2, t) for t in range(20)]
    got = fc.settled(samples, done_at=1.0)
    case('settled-never', got is None, 'index=%s' % got)

    samples = [(0.0, 3), (1.0, 50), (2.0, 50), (3.0, 50), (3.5, 50)]
    got = fc.settled(samples, done_at=3.0)
    case('settled-already-still', got == 3, 'index=%s (still since t=1.0, done at t=3.0)' % got)

    a, b = fc.text_lines(65536, 138), fc.text_lines(65536, 138)
    lines = a.split(b'\n')[:-1]
    ok = (a == b and len(a) == 65536 and a.endswith(b'\n') and all(32 <= c < 127 or c == 10 for c in a)
          and all(10 <= len(x) <= 120 for x in lines[:-1]) and fc.text_lines(65536, 139) != a)
    case('text-lines', ok, 'bytes=%d lines=%d deterministic=%s' % (len(a), len(lines), a == b))

    with tempfile.TemporaryDirectory() as d:
        got = getattr(fc, 'tmux_config', lambda *a: None)(Path(d), None)
        case('tmux-config-default', got == ['-f', '/dev/null'], 'argv=%s (no file: tmux keeps its default 2,000 lines)' % got)
        got = getattr(fc, 'tmux_config', lambda *a: None)(Path(d), 50000)
        text = Path(got[1]).read_text() if got and len(got) == 2 and got[0] == '-f' else ''
        case('tmux-config-history', text == 'set -g history-limit 50000\n', 'argv=%s text=%r' % (got, text))
        f = Path(d) / 'feed.txt'
        f.write_bytes(b'one line\n' * 10)
        want = hashlib.sha256(f.read_bytes()).hexdigest()
        held = getattr(fc, 'held_file', None)
        try:
            got = held(f, want) if held else 'absent'
        except (RuntimeError, OSError) as error:
            got = 'raised: %s' % error
        case('file-held-by-digest', got == (90, want), 'got=%s' % (got,))
        ok = False
        try:
            got = held(f, '0' * 64) if held else 'absent'
        except RuntimeError as error:
            got, ok = str(error), 'not the file named' in str(error)
        case('file-refused-on-digest', ok, 'got=%s' % got)

    failed = [name for name, ok in results if not ok]
    if failed:
        print('FAIL feed-cpu-decision: %d of %d cases: %s' % (len(failed), len(results), ' '.join(failed)), flush=True)
        return 1
    print('PASS feed-cpu-decision cases=%d' % len(results), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
