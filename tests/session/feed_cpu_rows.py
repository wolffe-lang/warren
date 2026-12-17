#!/usr/bin/env python3
"""feed-cpu-decision: tools/session/feed_cpu.py's pure parts (feed-cpu-vs-tmux, #138), held on cases at their limits.

The row's verdict: the held warren build at most #138's bar of 2.0 times tmux 3.4's CPU for the same pane output
(until the scroll path's first fix, #174, a regression guard of 2.25), with tmux and tmux again within 3% of each
other, or there is no comparison. Beside it: the server's CPU read from a /proc/<pid>/stat line, when a drive is over (its
output written, then the server's CPU still for a second), #138's drive as the default (tmux's history-limit 50000,
#138's 64 MiB file made from its recipe and held to its digest), a file a card names, held by its digest, the gate's
step (Linux alone, on the release build, the default drive and rounds) and the README's naming of the bar. Every
case prints one PASS or FAIL line; the row ends with its own and exits 1 on any miss.

  feed_cpu_rows.py
"""
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools' / 'session'))
import feed_cpu as fc  # noqa: E402

WATCHED_STEP = ('step feed-cpu-with-watchers python3 -I tools/session/feed_cpu.py --warren head="$root/target/release/warren" '
                '--watched 2 --out "$root/target/feed-cpu-watched"')
# protocol version 2's watch HELLO (versions 2 to 2, role 3, no size, depth 3, TERM xterm-256color) and the codec's
# own SUBSCRIBE golden (src/proto_rows/v2.lu: id 5, kinds 48, target work, initial), each a whole frame.
WATCH_HELLO = ('29000000010057524e0002000200030000000003000000000e00787465726d2d323536636f6c6f72'
               '00000000000000')
SUBSCRIBE_GOLDEN = '0f0000000d0005000000300000000400776f726b01'
GATE_STEP = ('step feed-cpu-vs-tmux python3 -I tools/session/feed_cpu.py --warren head="$root/target/release/warren" '
             '--rounds 15 --out "$root/target/feed-cpu"')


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

    why = fc.judge(made(8.35, 4.18, 4.17), 'warren')
    case('holds-at-the-bar', why == [], 'why=%s (trunk on #138\'s drive: 2.00)' % why)

    why = fc.judge(made(8.0, 4.0, 4.0), 'warren')
    case('holds-at-two', why == [], 'why=%s (2.000)' % why)

    why = fc.judge(made(8.02, 4.0, 4.0), 'warren')
    case('ratio-past-bar', len(why) == 1 and "times tmux's CPU, past #138's bar of 2.0" in why[0],
         'why=%s (2.005)' % why)

    # The old guard is gone: what held under 2.25 is past the bar.
    why = fc.judge(made(9.40, 4.18, 4.17), 'warren')
    case('old-guard-gone', len(why) == 1 and "past #138's bar of 2.0" in why[0], 'why=%s (2.249)' % why)

    got = (getattr(fc, 'LIMIT', None), getattr(fc, 'BAR', None), getattr(fc, 'CONTROL_LIMIT', None),
           getattr(fc, 'DEFAULT_HISTORY', None))
    case('named-limits', got == (2.0, 2.0, 0.03, 50000), 'LIMIT, BAR, CONTROL_LIMIT, DEFAULT_HISTORY = %s' % (got,))

    spread_fn = getattr(fc, 'control_spread', lambda _: None)
    paired = [{'round': r, 'tool': tool, 'status': 'ok', 'cpu_s': v}
              for r, x, y in [(0, 4., 4.), (1, 5., 4.5), (2, 4., 4.25)]
              for tool, v in [('tmux', x), ('tmux-again', y)]]
    spread = spread_fn(paired)
    case('paired-control-spread', spread == (3, 0.9, 1.0, 1.0625, 0.0625), 'spread=%s' % (spread,))
    case('incomplete-control-spread', spread_fn(paired[:-1]) is None and spread_fn(paired + paired[:1]) is None,
         'missing or duplicate rounds must not report spread')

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

    made_text = getattr(fc, 'issue_text', None)
    data = made_text() if made_text else b''
    got = (len(data), hashlib.sha256(data).hexdigest())
    case('issue-file', got == (67108866, 'c828afa324ca09b87649ac757fda5cba31cdf48cfff181e718f5d6246bbfd5e6'),
         'bytes=%d sha256=%s (#138\'s 64 MiB file from its recipe)' % got)
    lines = data.split(b'\n')[:-1]
    wide = sum(1 for x in lines if len(x) > 80)
    ok = bool(lines) and all(len(x) <= 119 for x in lines) and abs(wide / len(lines) - 0.266) < 0.005
    case('issue-file-shape', ok, 'lines=%d past-80=%d (%.1f%%)' % (len(lines), wide, 100 * wide / max(1, len(lines))))

    parser = getattr(fc, 'make_parser', None)
    a = parser().parse_args(['--warren', 'w=/x', '--out', '/o']) if parser else None
    got = (a.tmux_history, a.file, a.mib) if a else None
    case('default-drive', got == (50000, None, None), 'tmux-history, file, mib = %s (#138\'s drive unless a card '
         'names another)' % (got,))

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

    # The gate runs the row on Linux alone, on the release build, with the default drive and rounds: after the line
    # that ends every other host's gate, after the release leaf that proves the build, before pane-memory-vs-tmux.
    gate = (ROOT / 'tools' / 'gate').read_text().replace('\\\n', ' ').splitlines()
    at = {key: [i for i, x in enumerate(gate) if x.startswith(key)] for key in (
        '[ "$mode" = linux ] || exit 0', 'step release-leaf ', 'step feed-cpu-vs-tmux ', 'step pane-memory-vs-tmux ')}
    where = [v[0] if len(v) == 1 else None for v in at.values()]
    line = ' '.join(gate[where[2]].split()) if where[2] is not None else None
    rounds = (a.rounds, a.warmup) if a else None
    ok = None not in where and where == sorted(where) and line == GATE_STEP and rounds == (7, 2)
    case('gate-step-linux-release', ok, 'lines=%s step=%r rounds, warmup = %s' % (where, line, rounds))

    # The README names #138's bar as the bound, the fix that made it one (#174), the control and tmux's retention, and
    # no longer gives 2.25 as the bound.
    readme = (ROOT / 'README.md').read_text()
    blocks = [' '.join(b.split()) for b in re.split(r'\n(?=- )|\n\n', readme) if 'feed-cpu-vs-tmux' in b]
    want = ("at most #138's bar of 2.0", '#174', 'within 3%', 'history-limit 50000', 'twice the rows')
    missing = [w for w in want if not blocks or w not in blocks[0]]
    stale = bool(blocks) and 'at most 2.25' in blocks[0]
    case('readme-names-the-bar', len(blocks) == 1 and not missing and not stale,
         'blocks=%d missing=%s stale=%s' % (len(blocks), missing, stale))

    # It says where the step runs (no tier of its own: wherever the Linux gate runs) and what it adds there.
    want = ('wherever the Linux gate runs', 'the nightly', '15 measured rounds', 'paired tmux ratios')
    missing = [w for w in want if not blocks or w not in blocks[0]]
    case('readme-names-where-it-runs', len(blocks) == 1 and not missing, 'blocks=%d missing=%s' % (len(blocks), missing))

    # feed-cpu-with-watchers: the held build with two watchers against the held build, and the held build again as the
    # control; a report, never a failure, until three hosted runs give the control band (ruled 2026-12-16).
    hello = getattr(fc, 'watch_hello_frame', None)
    got = hello().hex() if hello else None
    case('watch-hello-frame', got == WATCH_HELLO, 'got=%s' % got)
    sub = getattr(fc, 'subscribe_frame', None)
    got = sub(5, 48, 'work', True).hex() if sub else None
    case('watch-subscribe-golden', got == SUBSCRIBE_GOLDEN, 'got=%s' % got)
    report = getattr(fc, 'watched_report', None)
    f = made(8.0, 4.0, 4.0, warren_watched=8.4, warren_again=8.08)
    line = report(f, 'warren', 2) if report else None
    want = ('REPORT feed-cpu-with-watchers watchers=2 unwatched-median-s=8.000 watched-median-s=8.400 '
            'against-unwatched=1.050 again-against-unwatched=1.010 band=0.03: reported, not held')
    case('watched-report', line == want, 'line=%r' % line)
    line = report(made(8.0, 4.0, 4.0, warren_watched=16.0, warren_again=8.0), 'warren', 2) if report else ''
    case('watched-report-not-held', line.startswith('REPORT ') and 'FAIL' not in line, 'line=%r' % line)
    steps = [' '.join(x.split()) for x in gate if x.startswith('step feed-cpu-with-watchers ')]
    order = [i for i, x in enumerate(gate) if x.startswith(('step feed-cpu-vs-tmux ', 'step feed-cpu-with-watchers ',
                                                             'step pane-memory-vs-tmux '))]
    case('gate-step-watched', steps == [WATCHED_STEP] and len(order) == 3 and
         gate[order[1]].startswith('step feed-cpu-with-watchers '), 'steps=%s order=%s' % (steps, order))
    blocks = [' '.join(b.split()) for b in re.split(r'\n(?=- )|\n\n', readme) if 'feed-cpu-with-watchers' in b]
    want = ('reported, not held', 'three hosted runs', 'two watchers')
    missing = [w for w in want if not blocks or w not in blocks[0]]
    case('readme-names-the-watched-report', len(blocks) == 1 and not missing, 'blocks=%d missing=%s' % (len(blocks), missing))

    # --watched drives no tmux, so it runs where there is none: its setup with nothing on PATH, and a warren that
    # ends at once so that no drive is measured, reports that and exits 0.
    with tempfile.TemporaryDirectory() as t:
        empty = Path(t) / 'empty'
        empty.mkdir()
        argv = [sys.executable, '-I', str(ROOT / 'tools' / 'session' / 'feed_cpu.py'), '--warren', 'head=/bin/false',
                '--watched', '2', '--mib', '1', '--rounds', '1', '--warmup', '0', '--out', str(Path(t) / 'out')]
        done = subprocess.run(argv, env={'PATH': str(empty), 'HOME': t, 'LC_ALL': 'C'}, cwd=t,
                              capture_output=True, text=True, timeout=120)
        want = 'REPORT feed-cpu-with-watchers: 3 of 3 drives not measured or left a server; no figures'
        case('watched-needs-no-tmux', done.returncode == 0 and want in done.stdout.splitlines(),
             'exit=%d stdout=%r stderr=%r' % (done.returncode, done.stdout[-300:], done.stderr[-300:]))

    failed = [name for name, ok in results if not ok]
    if failed:
        print('FAIL feed-cpu-decision: %d of %d cases: %s' % (len(failed), len(results), ' '.join(failed)), flush=True)
        return 1
    print('PASS feed-cpu-decision cases=%d' % len(results), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
