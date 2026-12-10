#!/usr/bin/env python3
"""pane-memory-vs-tmux: an idle pane's cost to warren's server against the pinned tmux 3.4's (Linux, the oracle image).

  pane_memory.py --warren WARREN --live LIVE_SO --out DIR

Each run is a fresh server in a scratch HOME (SHELL=/bin/sh, PATH /usr/bin:/bin, no configuration), its panes one a
tab, each running /bin/sh. The run is detached, settles 1.5 s, then reads the server's VmRSS from /proc and ends with
kill-server; the server must be gone within 8 s. warren's server is started directly (`warren server`) under the
live-bytes counter (tools/vt/live_bytes.c), which gives the heap bytes it holds beside what is resident.

warren, tmux and tmux again (the control: the two must agree within 3%, or there is no comparison) are interleaved,
five rounds at 1 and 32 panes, at 80x24 and at 160x50. Three more rounds at 80x24 run with one client attached in a
pseudo-terminal of the row's own; tmux grows with an attached client and warren does not, so that ratio is printed and
not held.

The row holds, detached, warren's slope a pane, (median at 32 - median at 1) / 31, to at most 112 KiB at 80x24 and
288 KiB at 160x50, and warren's resident size at 32 panes to at most 2.5 and 3.5 times tmux's (M2). These Linux values are
provisional until a baseline measured on Linux sets them; the bounds on the macOS rows (pane-cost-tabs and
pane-cost-tabs-160x50) stand. A tmux of another version is a FAIL by name, never a comparison.
"""
import argparse
import fcntl
import os
from pathlib import Path
import pty
import re
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import termios
import time

ROUNDS, ATTACHED_ROUNDS, COUNTS, SETTLE = 5, 3, (1, 32), 1.5
BOUNDS = {'80x24': (112, 2.5), '160x50': (288, 3.5)}
TOOLS = ('warren', 'tmux', 'tmux-again')


def env_for(base, cols, rows):
    return {'HOME': str(base / 'home'), 'SHELL': '/bin/sh', 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin',
            'TERM': 'xterm-256color', 'LANG': 'C.UTF-8', 'TMPDIR': str(base / 'tmp'),
            'XDG_CONFIG_HOME': str(base / 'config'), 'XDG_STATE_HOME': str(base / 'state'),
            'XDG_DATA_HOME': str(base / 'data'), 'COLUMNS': str(cols), 'LINES': str(rows),
            'WARREN_RUNTIME_DIR': str(base / 'run'), 'TMUX_TMPDIR': str(base / 'tmp')}


def run(argv, env, cwd, timeout=20):
    done = subprocess.run(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError('%s exit %d: %s' % (' '.join(argv[:3]), done.returncode, ' '.join(done.stderr.split())[:160]))
    return done.stdout


def rss_kb(pid):
    for line in Path('/proc/%d/status' % pid).read_text().splitlines():
        if line.startswith('VmRSS:'):
            return int(line.split()[1])
    raise RuntimeError('no VmRSS for %d' % pid)


def live_kb(path):
    for _ in range(3):
        got = dict(re.findall(r'(\S+)=(\d+)', Path(path).read_text()))
        if 'live' in got and got.get('check') == got['live']:
            return int(got['live']) / 1024
        time.sleep(0.02)
    raise RuntimeError('the live-bytes line was torn three reads running')


def attach_client(argv, env, base, cols, rows):
    """A client in a pseudo-terminal of the row's own, its output read and dropped."""
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
    child = subprocess.Popen(argv, env=env, cwd=base, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
    os.close(slave)
    os.set_blocking(master, False)
    return child, master


def drain(master):
    try:
        while os.read(master, 65536):
            pass
    except (BlockingIOError, OSError):
        pass


def one(args, tool, size, n, attached, tag):
    cols, rows = (int(x) for x in size.split('x'))
    base = args.out / 'scratch' / tag
    shutil.rmtree(base, ignore_errors=True)
    for d in ('home', 'tmp', 'config', 'state', 'data', 'run'):
        (base / d).mkdir(parents=True)
    env = env_for(base, cols, rows)
    server = client = master = pid = None
    result = {'tool': tool, 'size': size, 'n': n, 'attached': attached}
    try:
        if tool == 'warren':
            counter = base / 'live'
            server = subprocess.Popen([args.warren, 'server'], env=dict(env, LD_PRELOAD=args.live,
                                      WARREN_LIVE_FILE=str(counter)), cwd=base, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pid = server.pid
            until = time.time() + 5
            while not (base / 'run' / 'default').exists():
                if time.time() > until or server.poll() is not None:
                    raise RuntimeError('the server never made its socket')
                time.sleep(0.01)
            run([args.warren, 'new', '-d', '-s', 's'], env, base)
            for _ in range(n - 1):
                run([args.warren, 'new-tab', '-t', 's', '--', '/bin/sh'], env, base)
            panes = len(re.findall(r'"id":"p\d+"', run([args.warren, 'list', '--json'], env, base)))
            if attached:
                client, master = attach_client([args.warren, 'attach', '-t', 's'], env, base, cols, rows)
        else:
            sock = str(base / 'tmux.sock')
            run(['tmux', '-S', sock, '-f', '/dev/null', 'new-session', '-d', '-s', 's', '-x', str(cols), '-y', str(rows),
                 '/bin/sh'], env, base)
            for _ in range(n - 1):
                run(['tmux', '-S', sock, 'new-window', '-t', 's:', '/bin/sh'], env, base)
            pid = int(run(['tmux', '-S', sock, 'display-message', '-p', '#{pid}'], env, base).strip())
            panes = len(run(['tmux', '-S', sock, 'list-panes', '-a', '-F', '#{pane_pid}'], env, base).split())
            if attached:
                client, master = attach_client(['tmux', '-S', sock, 'attach', '-t', 's'], env, base, cols, rows)
        if panes != n:
            raise RuntimeError('%d panes listed, wanted %d' % (panes, n))
        until = time.time() + SETTLE
        while time.time() < until:
            if master is not None:
                drain(master)
            time.sleep(0.05)
        result['rss_kb'] = rss_kb(pid)
        if tool == 'warren':
            result['live_kb'] = live_kb(base / 'live')
        result['status'] = 'ok'
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        result['status'] = 'failed:' + ' '.join(str(error).split())[:200]
    finally:
        if client is not None:
            client.send_signal(signal.SIGHUP)
            try:
                client.wait(timeout=5)
            except subprocess.TimeoutExpired:
                client.kill()
                client.wait(timeout=5)
        if master is not None:
            os.close(master)
        stop = [args.warren, 'kill-server'] if tool == 'warren' else ['tmux', '-S', str(base / 'tmux.sock'), 'kill-server']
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
            until = time.time() + 8
            while Path('/proc/%d' % pid).exists() and time.time() < until:
                time.sleep(0.05)
            if Path('/proc/%d' % pid).exists():
                result['leftover'] = pid
    return result


def median(runs, tool, size, n, attached, key='rss_kb'):
    values = [r[key] for r in runs if r['status'] == 'ok' and key in r
              and (r['tool'], r['size'], r['n'], r['attached']) == (tool, size, n, attached)]
    return statistics.median(values) if values else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--warren', required=True)
    parser.add_argument('--live', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    version = subprocess.run(['tmux', '-V'], capture_output=True, text=True).stdout.strip()
    if version != 'tmux 3.4':
        print('FAIL pane-memory-vs-tmux: tmux is %r, not the pinned tmux 3.4' % version, flush=True)
        return 1
    plan = [(size, False, r) for size in BOUNDS for r in range(ROUNDS)] + [('80x24', True, r) for r in range(ATTACHED_ROUNDS)]
    runs = []
    for size, attached, rnd in plan:
        for n in COUNTS:
            for tool in TOOLS:
                tag = '%s-%s-%s-%d-%d' % (tool, size, 'attached' if attached else 'detached', n, rnd)
                r = one(args, tool, size, n, attached, tag)
                runs.append(r)
                print('RUN %s status=%s rss-kb=%s%s%s' % (tag, r['status'], r.get('rss_kb', '-'),
                      (' live-kb=%.1f' % r['live_kb']) if 'live_kb' in r else '',
                      (' LEFTOVER pid=%d' % r['leftover']) if 'leftover' in r else ''), flush=True)
    bad = [r for r in runs if r['status'] != 'ok' or 'leftover' in r]
    why = []
    if bad:
        why.append('%d of %d runs not measured or left a server' % (len(bad), len(runs)))
    lo, hi = COUNTS
    for size, attached in [(size, False) for size in BOUNDS] + [('80x24', True)]:
        m = {(t, n): median(runs, t, size, n, attached) for t in TOOLS for n in COUNTS}
        if None in m.values():
            why.append('%s %s: a median is missing' % (size, 'attached' if attached else 'detached'))
            continue
        slope = {t: (m[(t, hi)] - m[(t, lo)]) / (hi - lo) for t in TOOLS}
        live = [median(runs, 'warren', size, n, attached, 'live_kb') for n in COUNTS]
        live_slope = (live[1] - live[0]) / (hi - lo) if None not in live else float('nan')
        ratio, control = m[('warren', hi)] / m[('tmux', hi)], m[('tmux-again', hi)] / m[('tmux', hi)]
        state = 'attached' if attached else 'detached'
        print('MEASURE pane-memory size=%s %s warren-kb 1=%g 32=%g slope=%.1f live-slope=%.1f tmux-kb 1=%g 32=%g '
              'slope=%.1f tmux-again-kb 32=%g ratio=%.2f control=%.3f' % (
                  size, state, m[('warren', lo)], m[('warren', hi)], slope['warren'], live_slope, m[('tmux', lo)],
                  m[('tmux', hi)], slope['tmux'], m[('tmux-again', hi)], ratio, control), flush=True)
        if abs(control - 1) > 0.03:
            why.append('%s %s: tmux and tmux again differ by %.1f%%, so there is no comparison' % (
                size, state, abs(control - 1) * 100))
            continue
        if attached:
            continue
        bound_slope, bound_ratio = BOUNDS[size]
        if slope['warren'] > bound_slope:
            why.append('%s: %.1f KiB a pane, past %d' % (size, slope['warren'], bound_slope))
        if ratio > bound_ratio:
            why.append('%s: %.2f times tmux at 32 panes, past %.1f' % (size, ratio, bound_ratio))
    if why:
        print('FAIL pane-memory-vs-tmux: ' + '; '.join(why), flush=True)
        return 1
    print('PASS pane-memory-vs-tmux', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
