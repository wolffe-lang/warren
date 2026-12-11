#!/usr/bin/env python3
"""feed-cpu-vs-tmux: the CPU a pane's output costs warren's server against the pinned tmux 3.4's (Linux, the oracle
image; #138).

  feed_cpu.py --warren NAME=BINARY [--warren NAME=BINARY ...] --out DIR [--rounds 11] [--warmup 2] [--mib 64]
              [--tmux-history N] [--file PATH --file-sha256 HEX]
  feed_cpu.py --warren NAME=BINARY --out DIR --single NAME --go-file PATH [--mib 64] [the same options]

A drive: a fresh server in a scratch HOME (pane_memory.py's layout and environment, no configuration), one detached
session at 80x24 whose first pane is an idle /bin/sh, and a second tab (tmux: a second window) running
`cat FILE; : > DONE; exec /bin/sh`. FILE is MIB MiB of text lines the script makes from a fixed seed, or the file
--file names, refused unless its sha256 is --file-sha256's; its digest is printed. tmux runs with no configuration
file, so its default history of 2,000 lines, unless --tmux-history N gives it a file setting history-limit N. The
server's own CPU (utime + stime from /proc/<pid>/stat, not its children's) is read every 0.1 s; the drive
is over once DONE exists and the server's CPU has not moved for a second, within 300 s. The server is then ended with
kill-server and must be gone within 8 s.

Each round runs one drive of every warren build, of tmux and of tmux again (the A/A control), in an order that
rotates by one each round: WARMUP rounds first, not counted, then ROUNDS measured. The first --warren is the held
build: its median CPU at most 2.0 times tmux's (#138's done-when), with tmux and tmux again within 3% of each other,
or there is no comparison. Every other build is measured and printed, not held. A tmux other than 3.4 is a FAIL by
name.

--single NAME runs one drive of NAME for a profiler outside the process: it prints `SERVER-READY pid=N` once the
server and its session are up, waits (up to 120 s) for --go-file to exist, then makes the tab that feeds the file.

This is a timing row. It runs from a card on a quiet, pinned host, never as a default gate step; its pure parts are
held by tests/session/feed_cpu_rows.py (feed-cpu-decision) in the unit gate.
"""
import argparse
import hashlib
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pane_memory as pm  # noqa: E402  (the scratch layout, the environment, starting a server)

LIMIT, CONTROL_LIMIT, STILL, POLL, DRIVE_LIMIT, SEED = 2.0, 0.03, 1.0, 0.1, 300.0, 138
WORDS = ('the pane wrote a line of plain text to its terminal and the server kept every row it was given while '
         'history grew past the screen with numbers 0123456789 and marks , . ; : - _ / ( ) = + * # @ ! ? quiet '
         'build log output compile link test passed warning note error file module function return value').split()


def text_lines(size, seed=SEED):
    """SIZE bytes of printable ASCII text lines, each 10 to 120 characters and a newline, the same for the same seed;
    the last line is cut to fit and still ends with a newline."""
    x = seed
    out, total = [], 0
    while total < size:
        x = (x * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        target = 10 + (x >> 33) % 111
        words = []
        length = -1
        while length < target:
            x = (x * 6364136223846793005 + 1442695040888963407) % (1 << 64)
            word = WORDS[(x >> 33) % len(WORDS)]
            words.append(word)
            length += len(word) + 1
        line = ' '.join(words)[:target] + '\n'
        out.append(line)
        total += len(line)
    data = ''.join(out).encode('ascii')[:size]
    return data[:-1] + b'\n'


def stat_ticks(line):
    """utime + stime, in clock ticks, from a /proc/<pid>/stat line (fields 14 and 15; the process's own, not its
    children's). The command name may hold spaces and parentheses, so the fields are counted after the last ')'."""
    fields = line[line.rindex(')') + 2:].split()
    return int(fields[11]) + int(fields[12])


def settled(samples, done_at, still=STILL):
    """The index of the first sample at or after DONE_AT at which the CPU has not moved for STILL seconds; None when
    no sample does. SAMPLES is [(seconds, ticks)] in time order."""
    last = changed_at = None
    for i, (t, ticks) in enumerate(samples):
        if ticks != last:
            last, changed_at = ticks, t
        if done_at is not None and t >= done_at and t - changed_at >= still:
            return i
    return None


def figures(runs):
    """{tool: {'median', 'least', 'n'}} over the runs measured whole."""
    out = {}
    for tool in dict.fromkeys(r['tool'] for r in runs):
        values = [r['cpu_s'] for r in runs if r['tool'] == tool and r['status'] == 'ok']
        if values:
            out[tool] = {'median': statistics.median(values), 'least': min(values), 'n': len(values)}
    return out


def judge(f, held, limit=LIMIT, control_limit=CONTROL_LIMIT):
    """The reasons the held build does not hold; empty when it holds."""
    control = f['tmux-again']['median'] / f['tmux']['median']
    if abs(control - 1) > control_limit:
        return ['tmux and tmux again differ by %.1f%%, so there is no comparison' % (abs(control - 1) * 100)]
    ratio = f[held]['median'] / f['tmux']['median']
    if ratio > limit:
        return ["%s: %.2f times tmux's CPU, past %.1f" % (held, ratio, limit)]
    return []


def tmux_config(base, history):
    """tmux's -f argument: /dev/null (its default history of 2,000 lines) when HISTORY is None, else a file in BASE
    setting history-limit HISTORY."""
    if history is None:
        return ['-f', '/dev/null']
    conf = Path(base) / 'tmux.conf'
    conf.write_text('set -g history-limit %d\n' % history)
    return ['-f', str(conf)]


def held_file(path, sha256):
    """(bytes, sha256) of a feed file given by the card, refused unless its digest is the one named."""
    data = Path(path).read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != sha256:
        raise RuntimeError('%s is not the file named: sha256 %s, wanted %s' % (path, got, sha256))
    return len(data), got


def ticks_of(pid):
    return stat_ticks(Path('/proc/%d/stat' % pid).read_text())


def drive(binary, tool, out, feed, tag, go_file=None, history=None):
    """One drive; {'tool', 'status', 'cpu_s', 'wall_s'} ('leftover' when the server outlived kill-server)."""
    base = out / 'scratch' / tag
    pm.scratch(base)
    env = pm.env_for(base, 80, 24)
    done = base / 'done'
    command = "cat '%s'; : > '%s'; exec /bin/sh" % (feed, done)
    sock = str(base / 'tmux.sock')
    server, pid, result = None, None, {'tool': tool}
    start = time.monotonic()
    try:
        if binary:
            server = pm.spawn_warren(binary, env, base)
            pid = server.pid
            pm.wait_socket(server, base)
            pm.run([binary, 'new', '-d', '-s', 's'], env, base)
        else:
            pm.run(['tmux', '-S', sock] + tmux_config(base, history) + ['new-session', '-d', '-s', 's', '-x', '80', '-y', '24',
                    '/bin/sh'], env, base)
            pid = int(pm.run(['tmux', '-S', sock, 'display-message', '-p', '#{pid}'], env, base).strip())
        if go_file is not None:
            print('SERVER-READY pid=%d' % pid, flush=True)
            until = time.monotonic() + 120
            while not Path(go_file).exists():
                if time.monotonic() > until:
                    raise RuntimeError('no go file within 120 s')
                time.sleep(0.05)
        if binary:
            pm.run([binary, 'new-tab', '-t', 's', '--', '/bin/sh', '-c', command], env, base)
        else:
            pm.run(['tmux', '-S', sock, 'new-window', '-t', 's:', command], env, base)
        samples, done_at = [], None
        while True:
            t = time.monotonic() - start
            samples.append((t, ticks_of(pid)))
            if done_at is None and done.exists():
                done_at = t
            if settled(samples, done_at) is not None:
                break
            if t > DRIVE_LIMIT:
                raise RuntimeError('the drive did not settle within %d s' % DRIVE_LIMIT)
            time.sleep(POLL)
        result['cpu_s'] = samples[-1][1] / os.sysconf('SC_CLK_TCK')
        result['wall_s'] = samples[-1][0]
        result['status'] = 'ok'
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        result['status'] = 'failed:' + ' '.join(str(error).split())[:200]
    finally:
        stop = [binary, 'kill-server'] if binary else ['tmux', '-S', sock, 'kill-server']
        try:
            subprocess.run(stop, env=env, cwd=base, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if server is not None:
            try:
                server.wait(timeout=8)
            except subprocess.TimeoutExpired:
                server.send_signal(signal.SIGTERM)
                server.wait(timeout=8)
                result['leftover'] = pid
        elif pid is not None:
            until = time.monotonic() + 8
            while Path('/proc/%d' % pid).exists() and time.monotonic() < until:
                time.sleep(0.05)
            if Path('/proc/%d' % pid).exists():
                result['leftover'] = pid
    return result


def run_line(tag, r):
    return 'RUN %s status=%s cpu-s=%s wall-s=%s%s' % (
        tag, r['status'], ('%.3f' % r['cpu_s']) if 'cpu_s' in r else '-',
        ('%.2f' % r['wall_s']) if 'wall_s' in r else '-', (' LEFTOVER pid=%d' % r['leftover']) if 'leftover' in r else '')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--warren', action='append', required=True, help='NAME=BINARY; the first is held')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=11)
    parser.add_argument('--warmup', type=int, default=2)
    parser.add_argument('--mib', type=int, default=64)
    parser.add_argument('--single')
    parser.add_argument('--go-file')
    parser.add_argument('--tmux-history', type=int)
    parser.add_argument('--file')
    parser.add_argument('--file-sha256')
    args = parser.parse_args()
    builds = dict(w.split('=', 1) for w in args.warren)
    if len(builds) != len(args.warren) or {'tmux', 'tmux-again'} & set(builds):
        parser.error('each --warren needs a distinct NAME, and tmux and tmux-again are taken')
    held = args.warren[0].split('=', 1)[0]
    version = subprocess.run(['tmux', '-V'], capture_output=True, text=True).stdout.strip()
    if version != 'tmux 3.4':
        print('FAIL feed-cpu-vs-tmux: tmux is %r, not the pinned tmux 3.4' % version, flush=True)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    if args.file:
        if not args.file_sha256:
            parser.error('--file needs --file-sha256')
        feed = Path(args.file)
        try:
            n, h = held_file(feed, args.file_sha256)
        except (RuntimeError, OSError) as error:
            print('FAIL feed-cpu-vs-tmux: %s' % error, flush=True)
            return 1
        print('FILE %s bytes=%d sha256=%s given' % (feed.name, n, h), flush=True)
    else:
        feed = args.out / ('feed-%dm.txt' % args.mib)
        data = text_lines(args.mib << 20)
        feed.write_bytes(data)
        print('FILE %s bytes=%d sha256=%s seed=%d' % (feed.name, len(data), hashlib.sha256(data).hexdigest(), SEED),
              flush=True)
    print('TMUX history=%s' % ('default (2,000; -f /dev/null)' if args.tmux_history is None else args.tmux_history),
          flush=True)
    binary_of = dict(builds, **{'tmux': None, 'tmux-again': None})
    if args.single:
        if args.single not in binary_of or not args.go_file:
            parser.error('--single needs a known NAME and --go-file')
        r = drive(binary_of[args.single], args.single, args.out, feed, 'single-' + args.single, args.go_file,
                  args.tmux_history)
        print(run_line('%s-single' % args.single, r), flush=True)
        return 0 if r['status'] == 'ok' and 'leftover' not in r else 1
    tools = list(builds) + ['tmux', 'tmux-again']
    runs = []
    for rnd in range(args.warmup + args.rounds):
        k = rnd % len(tools)
        for tool in tools[k:] + tools[:k]:
            warm = rnd < args.warmup
            tag = '%s-%s%d' % (tool, 'warm' if warm else '', rnd - (0 if warm else args.warmup))
            r = drive(binary_of[tool], tool, args.out, feed, tag, history=args.tmux_history)
            print(run_line(tag, r), flush=True)
            if not warm:
                runs.append(r)
    why = []
    bad = [r for r in runs if r['status'] != 'ok' or 'leftover' in r]
    if bad:
        why.append('%d of %d drives not measured or left a server' % (len(bad), len(runs)))
    f = figures(runs)
    if not {'tmux', 'tmux-again', held} <= set(f):
        why.append('a median is missing')
    else:
        for tool in tools:
            if tool in f:
                print('MEASURE feed-cpu tool=%s median-s=%.3f least-s=%.3f runs=%d against-tmux=%.3f' % (
                    tool, f[tool]['median'], f[tool]['least'], f[tool]['n'], f[tool]['median'] / f['tmux']['median']),
                    flush=True)
        print('MEASURE feed-cpu control=%.4f held=%s' % (f['tmux-again']['median'] / f['tmux']['median'], held),
              flush=True)
        why.extend(judge(f, held))
    if why:
        print('FAIL feed-cpu-vs-tmux: ' + '; '.join(why), flush=True)
        return 1
    print('PASS feed-cpu-vs-tmux', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
