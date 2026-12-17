#!/usr/bin/env python3
"""feed-cpu-vs-tmux: the CPU a pane's output costs warren's server against the pinned tmux 3.4's (Linux, the oracle
image; #138).

  feed_cpu.py --warren NAME=BINARY [--warren NAME=BINARY ...] --out DIR [--rounds 7] [--warmup 2]
              [--tmux-history N|default] [--mib N | --file PATH --file-sha256 HEX]
  feed_cpu.py --warren NAME=BINARY --out DIR --single NAME --go-file PATH [the same options]

A drive: a fresh server in a scratch HOME (pane_memory.py's layout and environment, no configuration), one detached
session at 80x24 whose first pane is an idle /bin/sh, and a second tab (tmux: a second window) running
`cat FILE; : > DONE; exec /bin/sh`. By default this is #138's drive: FILE is #138's 64 MiB file, made by
issue_text() from its recipe and refused unless it is the digest #138 measured, and tmux runs with history-limit
50000, as #138's measurement did. On this text warren's 2 MiB history ring holds about 24,000 rows, so tmux keeps
about twice warren's rows; at tmux's default of 2,000 it would keep a twelfth, and tmux's CPU on this drive is about a
quarter lower. A card may name another drive: --tmux-history N (or `default`, no configuration file), --mib N (the
first N MiB of the same file, a short smoke, not held), or --file PATH, refused unless its sha256 is --file-sha256's.
Every file's digest is printed. The server's own CPU (utime + stime from /proc/<pid>/stat, not its children's) is
read every 0.1 s; the drive is over once DONE exists and the server's CPU has not moved for a second, within 300 s.
The server is then ended with kill-server and must be gone within 8 s.

Each round runs one drive of every warren build, of tmux and of tmux again (the A/A control), in an order that
rotates by one each round: WARMUP rounds first, not counted, then ROUNDS measured. The first --warren is the held
build: its median CPU at most LIMIT, #138's bar of 2.0, times tmux's, with tmux and tmux again within 3% of each
other, or there is no comparison. Until the scroll path's first fix (#174) LIMIT was a regression guard of 2.25: on
this drive trunk read 2.00 times tmux (round by round 1.94 to 2.04), on the bar within the noise, so a bound of 2.0
would have decided each run by chance. Every other build is measured and printed, not held. A tmux other than 3.4 is a FAIL by name.

--single NAME runs one drive of NAME for a profiler outside the process: it prints `SERVER-READY pid=N` once the
server and its session are up, waits (up to 120 s) for --go-file to exist, then makes the tab that feeds the file.

--watched N runs feed-cpu-with-watchers instead: each round drives the held build, the held build with N watch
connections (protocol version 2's role 3, each subscribed to every event kind and read by a thread that discards what
it reads) and the held build again, the A/A control; it prints the watched median against the unwatched and the
control's, as REPORT, and exits 0 whatever they are: it is reported, not held, until three hosted runs give the
control band. tmux is not driven.

This is a timing row, and a step of the Linux gate: `tools/gate linux` runs it after the release leaf, on the release
build (target/release/warren), in #138's drive with 2 warm-up and 15 measured rounds, held to #138's bar of 2.0 and
the 3% control. A hosted runner is a shared machine; the control is what says a run compared like with like, and a run
whose control is past 3% fails by that reason alone. Measurements on a dedicated machine use the same script with
other builds and drives. The paired tmux/tmux ratios are printed even when the 3% control fails. Its pure parts are held by tests/session/feed_cpu_rows.py (feed-cpu-decision) in the unit
gate.
"""
import argparse
import hashlib
import os
from pathlib import Path
import signal
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pane_memory as pm  # noqa: E402  (the scratch layout, the environment, starting a server)

# The held build's bound is #138's bar of 2.0 since the scroll path's first fix (#174). Before it, trunk read 2.00
# times tmux on #138's drive, on the bar within the noise, and the bound was a regression guard of 2.25.
LIMIT, BAR, CONTROL_LIMIT = 2.0, 2.0, 0.03
STILL, POLL, DRIVE_LIMIT = 1.0, 0.1, 300.0
# The event kinds a watch connection asks for: 1 to 11 (docs/PROTOCOL.md section 7).
WATCH_KINDS = 2047
# #138's drive: tmux keeps history-limit 50000 rows (on this text warren's 2 MiB ring holds about 24,000, at about 87
# bytes a row, so tmux keeps about twice warren's rows; at its default 2,000 it would keep a twelfth), and the file is
# #138's, made from its recipe below and held to its digest.
DEFAULT_HISTORY = 50000
ISSUE_POOL_SEED, ISSUE_STREAM_STATE = 20261122, 0xF03C96A457429634
ISSUE_BYTES, ISSUE_SHA256 = 67108866, 'c828afa324ca09b87649ac757fda5cba31cdf48cfff181e718f5d6246bbfd5e6'
MASK = (1 << 64) - 1


class SplitMix64:
    def __init__(self, state):
        self.state = state & MASK

    def below(self, n):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK
        return (z ^ (z >> 31)) % n


def issue_text(target=64 << 20):
    """#138's file, or for a smaller TARGET its first lines: a pool of 4,096 lines of 5 to 15 words, from a vocabulary
    of 3,000 words of 2 to 9 lowercase letters (SplitMix64 from ISSUE_POOL_SEED), then lines drawn from the pool from
    ISSUE_STREAM_STATE until TARGET bytes are reached, about one in 1,024 replaced by `the needle NNN in a line`. At
    64 MiB it is ISSUE_BYTES long with sha256 ISSUE_SHA256: 1,028,654 lines of 18 to 119 characters, 26.6% of them
    past 80 columns."""
    r = SplitMix64(ISSUE_POOL_SEED)
    letters = b'abcdefghijklmnopqrstuvwxyz'

    def word():
        n = 2 + r.below(8)
        return bytes(letters[r.below(26)] for _ in range(n))
    vocab = [word() for _ in range(3000)]
    pool = []
    for _ in range(4096):
        count = 5 + r.below(11)
        pool.append(b' '.join(vocab[r.below(3000)] for _ in range(count)) + b'\n')
    s = SplitMix64(ISSUE_STREAM_STATE)
    out, size = [], 0
    while size < target:
        line = pool[s.below(4096)]
        if s.below(1024) == 0:
            line = b'the needle %03d in a line\n' % s.below(1000)
        out.append(line)
        size += len(line)
    return b''.join(out)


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


def control_spread(runs):
    """Same-round tmux-again/tmux ratios; incomplete pairs cannot give a spread."""
    by_tool = {'tmux': {}, 'tmux-again': {}}
    for run in runs:
        if run['tool'] not in by_tool:
            continue
        rows = by_tool[run['tool']]
        r = run['round']
        if run['status'] != 'ok' or run['cpu_s'] <= 0 or r in rows:
            return None
        rows[r] = run['cpu_s']
    base, again = by_tool.values()
    if not base or base.keys() != again.keys():
        return None
    ratios = [again[r] / base[r] for r in base]
    return len(ratios), min(ratios), statistics.median(ratios), max(ratios), statistics.median(abs(x-1) for x in ratios)


def judge(f, held, limit=LIMIT, control_limit=CONTROL_LIMIT):
    """The reasons the held build does not hold; empty when it holds."""
    control = f['tmux-again']['median'] / f['tmux']['median']
    if abs(control - 1) > control_limit:
        return ['tmux and tmux again differ by %.1f%%, so there is no comparison' % (abs(control - 1) * 100)]
    ratio = f[held]['median'] / f['tmux']['median']
    if ratio > limit:
        return ["%s: %.3f times tmux's CPU, past #138's bar of %.1f" % (held, ratio, limit)]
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


def text_bytes(text):
    """A protocol `str`: a u16 length, then the UTF-8 bytes."""
    data = text.encode()
    return struct.pack('<H', len(data)) + data


def frame(kind, payload):
    """One unfragmented frame: a u32 length, the type, flags 0, the payload (docs/PROTOCOL.md section 1)."""
    return struct.pack('<IBB', len(payload), kind, 0) + payload


def watch_hello_frame():
    """A watch HELLO: versions 2 to 2, role 3, no size, depth 3, TERM xterm-256color, no target, no cwd, no
    environment (docs/PROTOCOL.md sections 2 and 7)."""
    payload = (b'WRN\x00' + struct.pack('<HHBHHBI', 2, 2, 3, 0, 0, 3, 0) + text_bytes('xterm-256color') +
               text_bytes('') + b'\x00' + text_bytes('') + struct.pack('<H', 0))
    return frame(1, payload)


def subscribe_frame(ident, kinds, target, initial):
    """A SUBSCRIBE (type 0d): id, kinds, target, options (bit 0 initial)."""
    return frame(13, struct.pack('<II', ident, kinds) + text_bytes(target) + bytes([1 if initial else 0]))


def read_frame(sock):
    """(type, payload) of the next frame; RuntimeError at the end of the stream."""
    def exactly(n):
        data = b''
        while len(data) < n:
            part = sock.recv(n - len(data))
            if not part:
                raise RuntimeError('the watch connection ended')
            data += part
        return data
    length, kind, _flags = struct.unpack('<IBB', exactly(6))
    return kind, exactly(length)


def discard(sock):
    """Read and drop everything until the stream ends."""
    try:
        while sock.recv(65536):
            pass
    except OSError:
        pass


def watch_open(path):
    """A watch connection subscribed to every event kind (WATCH_KINDS), read by a thread from then on."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(10)
    sock.connect(path)
    sock.sendall(watch_hello_frame())
    kind, _ = read_frame(sock)
    if kind != 0x81:
        raise RuntimeError('a watch HELLO was answered by type %#x, not WELCOME' % kind)
    sock.sendall(subscribe_frame(1, WATCH_KINDS, '', False))
    while True:
        kind, payload = read_frame(sock)
        if kind == 0x88:
            if len(payload) < 5 or payload[4] != 0:
                raise RuntimeError('SUBSCRIBE was refused')
            break
    sock.settimeout(None)
    threading.Thread(target=discard, args=(sock,), daemon=True).start()
    return sock


def watched_report(f, held, n):
    """feed-cpu-with-watchers' line: the held build with N watchers and the held build again, each against the held
    build alone. Reported, not held, until three hosted runs give the control band."""
    alone = f[held]['median']
    watched = f[held + '-watched']['median']
    again = f[held + '-again']['median']
    return ('REPORT feed-cpu-with-watchers watchers=%d unwatched-median-s=%.3f watched-median-s=%.3f '
            'against-unwatched=%.3f again-against-unwatched=%.3f band=%.2f: reported, not held' % (
                n, alone, watched, watched / alone, again / alone, CONTROL_LIMIT))


def ticks_of(pid):
    return stat_ticks(Path('/proc/%d/stat' % pid).read_text())


def drive(binary, tool, out, feed, tag, go_file=None, history=None, watchers=0):
    """One drive; {'tool', 'status', 'cpu_s', 'wall_s'} ('leftover' when the server outlived kill-server)."""
    base = out / 'scratch' / tag
    pm.scratch(base)
    env = pm.env_for(base, 80, 24)
    done = base / 'done'
    command = "cat '%s'; : > '%s'; exec /bin/sh" % (feed, done)
    sock = str(base / 'tmux.sock')
    server, pid, result = None, None, {'tool': tool}
    watching = []
    start = time.monotonic()
    try:
        if binary:
            server = pm.spawn_warren(binary, env, base)
            pid = server.pid
            pm.wait_socket(server, base)
            pm.run([binary, 'new', '-d', '-s', 's'], env, base)
            for _ in range(watchers):
                watching.append(watch_open(str(base / 'run' / 'default')))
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
        for w in watching:
            try:
                w.close()
            except OSError:
                pass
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


def history_value(text):
    """--tmux-history: a row count, or `default` for tmux's own (no configuration file)."""
    return None if text == 'default' else int(text)


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--warren', action='append', required=True, help='NAME=BINARY; the first is held')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=7)
    parser.add_argument('--warmup', type=int, default=2)
    parser.add_argument('--mib', type=int, help="the first MIB MiB of #138's file, for a short smoke; not held")
    parser.add_argument('--single')
    parser.add_argument('--go-file')
    parser.add_argument('--tmux-history', type=history_value, default=DEFAULT_HISTORY)
    parser.add_argument('--file')
    parser.add_argument('--file-sha256')
    parser.add_argument('--watched', type=int, help='feed-cpu-with-watchers: the held build with N watchers, reported')
    return parser


def main():
    parser = make_parser()
    args = parser.parse_args()
    builds = dict(w.split('=', 1) for w in args.warren)
    if len(builds) != len(args.warren) or {'tmux', 'tmux-again'} & set(builds):
        parser.error('each --warren needs a distinct NAME, and tmux and tmux-again are taken')
    held = args.warren[0].split('=', 1)[0]
    # Only the comparison with tmux needs tmux: --watched drives warren alone.
    if not args.watched:
        try:
            version = subprocess.run(['tmux', '-V'], capture_output=True, text=True).stdout.strip()
        except OSError:
            version = 'not on PATH'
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
        data = issue_text((args.mib or 64) << 20)
        digest = hashlib.sha256(data).hexdigest()
        if args.mib is None and (len(data), digest) != (ISSUE_BYTES, ISSUE_SHA256):
            print("FAIL feed-cpu-vs-tmux: #138's file came out %d bytes, sha256 %s, not %d and %s" % (
                len(data), digest, ISSUE_BYTES, ISSUE_SHA256), flush=True)
            return 1
        feed = args.out / ('issue-%dm.txt' % (args.mib or 64))
        feed.write_bytes(data)
        print('FILE %s bytes=%d sha256=%s %s' % (feed.name, len(data), digest,
              "#138's" if args.mib is None else "the first %d MiB of #138's, not held" % args.mib), flush=True)
    if not args.watched:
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
    if args.watched:
        return watched_main(args, builds[held], held, feed)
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
                runs.append(dict(r, round=rnd - args.warmup))
    why = []
    bad = [r for r in runs if r['status'] != 'ok' or 'leftover' in r]
    if bad:
        why.append('%d of %d drives not measured or left a server' % (len(bad), len(runs)))
    spread = control_spread(runs)
    if spread is not None and spread[0] == args.rounds:
        print('MEASURE feed-cpu pairs=%d min-ratio=%.4f median-ratio=%.4f max-ratio=%.4f '
              'median-absolute-deviation-from-one=%.4f' % spread, flush=True)
    else:
        why.append('incomplete tmux same-round spread')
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


def watched_main(args, binary, held, feed):
    """feed-cpu-with-watchers: rounds of the held build alone, with args.watched watchers, and alone again; the report
    line, and exit 0 whatever it says (reported, not held)."""
    tools = [held, held + '-watched', held + '-again']
    runs = []
    for rnd in range(args.warmup + args.rounds):
        k = rnd % len(tools)
        for tool in tools[k:] + tools[:k]:
            warm = rnd < args.warmup
            tag = '%s-%s%d' % (tool, 'warm' if warm else '', rnd - (0 if warm else args.warmup))
            n = args.watched if tool.endswith('-watched') else 0
            r = drive(binary, tool, args.out, feed, tag, watchers=n)
            print(run_line(tag, r), flush=True)
            if not warm:
                runs.append(r)
    bad = [r for r in runs if r['status'] != 'ok' or 'leftover' in r]
    f = figures(runs)
    if bad or not set(tools) <= set(f):
        print('REPORT feed-cpu-with-watchers: %d of %d drives not measured or left a server; no figures' % (
            len(bad), len(runs)), flush=True)
        return 0
    print(watched_report(f, held, args.watched), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
