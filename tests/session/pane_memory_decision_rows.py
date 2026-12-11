#!/usr/bin/env python3
"""pane-memory-decision: pane-memory-vs-tmux's verdict on one state (tools/session/pane_memory.py's figures() and
judge()), held on what hosted Linux jobs measured and on cases at its limits (#169).

The hosted readings are tests/session/pane-memory-hosted.runs: every RUN line of ten hosted jobs, verbatim, a block a
job. Eight blocks are at or after the 24-byte cell (#160), when today's bounds were set; two are earlier, and only their
tmux control is read here. Every case prints one PASS or FAIL line; the row ends with its own PASS or FAIL line and
exits 1 on any miss.

  pane_memory_decision_rows.py [FIXTURE]
"""
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'session'))
import pane_memory as pm  # noqa: E402

TAG = re.compile(r'(warren|tmux-again|tmux)-(\d+x\d+)-(detached|attached)-(\d+)-(\d+)$')
STATES = [('80x24', False), ('160x50', False), ('80x24', True)]


def blocks(path):
    """[(header fields, runs)], each run as pane_memory's one() returns it."""
    out = []
    for line in Path(path).read_text().splitlines():
        if line.startswith('# block '):
            out.append((dict(f.split('=', 1) for f in line[8:].split()), []))
        elif line.startswith('RUN '):
            tag = line.split()[1]
            tool, size, state, n, _ = TAG.match(tag).groups()
            r = {'tool': tool, 'size': size, 'n': int(n), 'attached': state == 'attached',
                 'status': re.search(r'status=(\S+)', line).group(1),
                 'rss_kb': int(re.search(r'rss-kb=(\d+)', line).group(1))}
            live = re.search(r'live-kb=([0-9.]+)', line)
            if live:
                r['live_kb'] = float(live.group(1))
            out[-1][1].append(r)
    return out


def runs_of(all_blocks, run, attempt='1'):
    return next(b[1] for b in all_blocks if b[0]['run'] == run and b[0]['attempt'] == attempt)


def made(control, ratio=2.0, slope=70.0):
    """A state's figures as judge() reads them, made for a case."""
    return {'slope': {'warren': slope}, 'ratio': ratio, 'control': control}


def no_comparison(why):
    return len(why) == 1 and 'so there is no comparison' in why[0]


def main():
    fixture = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name('pane-memory-hosted.runs')
    every = blocks(fixture)
    eras = [b[0]['era'] for b in every]
    if eras.count('m2') != 8 or eras.count('before-m2') != 2 or any(len(b[1]) != 78 for b in every):
        print('FAIL pane-memory-decision: the fixture is not ten blocks of 78 runs (8 m2, 2 before-m2)', flush=True)
        return 1
    results = []

    def case(name, ok, detail):
        results.append((name, ok))
        print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail), flush=True)

    for name, run, attempt in (('hosted-169', '48654812453', '1'), ('hosted-157', '48681305795', '1')):
        f = pm.figures(runs_of(every, run, attempt), '160x50', False)
        why = pm.judge('160x50', False, f)
        case(name, why == [], 'run=%s control=%.3f ratio=%.2f why=%s' % (run, f['control'], f['ratio'], why))

    whys = {c: pm.judge('80x24', False, made(c)) for c in (1.101, 0.899)}
    case('control-past-10', all(no_comparison(w) for w in whys.values()), 'why=%s' % whys)

    whys = {c: pm.judge('80x24', False, made(c)) for c in (1.099, 0.901)}
    case('control-inside-10', all(w == [] for w in whys.values()), 'why=%s' % whys)

    runs = runs_of(every, '48681305795', '1')
    f = pm.figures(runs, '160x50', False)
    pooled = statistics.median(r['rss_kb'] for r in runs if r['tool'] in ('tmux', 'tmux-again')
                               and (r['size'], r['n'], r['attached']) == ('160x50', 32, False))
    want = f['m'][('warren', 32)] / pooled
    case('pooled-denominator', abs(f['ratio'] - want) < 1e-9,
         'warren-kb=%g pooled-kb=%g ratio=%.2f want=%.2f' % (f['m'][('warren', 32)], pooled, f['ratio'], want))

    why = pm.judge('80x24', True, made(1.06, ratio=2.11))
    case('attached-control-printed', why == [], 'why=%s' % why)

    why = pm.judge('80x24', False, made(1.0, ratio=2.6))
    case('ratio-past', len(why) == 1 and 'times tmux at 32 panes, past 2.5' in why[0], 'why=%s' % why)

    why = pm.judge('160x50', False, made(1.0, ratio=3.0, slope=300.0))
    case('slope-past', len(why) == 1 and 'KiB a pane, past 288' in why[0], 'why=%s' % why)

    held, missed = 0, []
    for head, runs in every:
        if head['era'] != 'm2':
            continue
        for size, attached in STATES:
            why = pm.judge(size, attached, pm.figures(runs, size, attached))
            held += 1
            if why:
                missed.append('%s/%s %s %s: %s' % (head['run'], head['attempt'], size,
                                                  'attached' if attached else 'detached', why))
    case('hosted-history', held == 24 and not missed, 'states=%d missed=%s' % (held, missed))

    read, missed = 0, []
    for head, runs in every:
        if head['era'] != 'before-m2':
            continue
        for size, attached in STATES:
            f = pm.figures(runs, size, attached)
            read += 1
            if any('no comparison' in w for w in pm.judge(size, attached, f)):
                missed.append('%s %s control=%.3f' % (head['run'], size, f['control']))
    case('control-history', read == 6 and not missed, 'states=%d missed=%s' % (read, missed))

    failed = [name for name, ok in results if not ok]
    if failed:
        print('FAIL pane-memory-decision: %d of %d cases: %s' % (len(failed), len(results), ' '.join(failed)), flush=True)
        return 1
    print('PASS pane-memory-decision cases=%d' % len(results), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
