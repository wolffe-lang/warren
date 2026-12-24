#!/usr/bin/env python3
"""Linux only: cross one minute without input, then inspect the first new image."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/session'))
import pane_memory as rig

MINUTE = 60_000_000_000


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def snapshot(pid):
    start = time.monotonic_ns()
    wall = time.time_ns()
    tasks = {}
    for task in (Path('/proc') / str(pid) / 'task').iterdir():
        stat = (task / 'stat').read_text().rsplit(')', 1)[1].split()
        state = dict(line.split(':', 1) for line in (task / 'status').read_text().splitlines())
        tasks[task.name, stat[19]] = (int((task / 'schedstat').read_text().split()[0]),
                                      int(state['voluntary_ctxt_switches']),
                                      int(state['nonvoluntary_ctxt_switches']))
    end = time.monotonic_ns()
    require(tasks and end - start <= 25_000_000 and end - start < wall % MINUTE < MINUTE - (end - start),
            'incomplete or ambiguous endpoint')
    return start, wall, tasks, end


def silence(pid):
    a, wa, left, start = snapshot(pid)
    time.sleep(60)
    end, wb, right, b = snapshot(pid)
    require(left.keys() == right.keys(), 'server thread identity changed')
    require(MINUTE <= end - start <= b - a <= MINUTE + 50_000_000, 'bad interval')
    require(wb // MINUTE - wa // MINUTE == 1 and abs(wb - wa - (end - a)) <= 10_000_000, 'bad clock exposure')
    deltas = [[r - l for r, l in zip(right[k], left[k])] for k in left]
    require(all(min(row) >= 0 for row in deltas), 'counter regression')
    return tuple(map(sum, zip(*deltas)))


def check(warren, peer, base):
    rig.scratch(base)
    env = dict(rig.env_for(base, 240, 82), TZ='UTC', WARREN_PANE_COMMAND='/bin/cat', WARREN_LIFETIME_MS='180000')
    config = base / 'config/warren'
    config.mkdir()
    (config / 'warren.toml').write_text('restore = false\n')
    server = rig.spawn_warren(warren, env, base)
    try:
        rig.wait_socket(server, base)
        rig.run([warren, 'new', '-d', '-s', 's'], env, base)
        # Leave room for setup and the clock reads on both sides of the boundary.
        if time.time() % 60 > 54:
            time.sleep(7)
        print(rig.run([peer, '--clock-view', env['WARREN_RUNTIME_DIR'], 'prime'], env, base), end='')
        until = time.monotonic() + 3
        while True:
            session, = json.loads(rig.run([warren, 'list', '--json'], env, base))['sessions']
            if session['clients'] == 0:
                break
            require(time.monotonic() < until, 'last client did not detach')
            time.sleep(.01)
        time.sleep(2)
        cpu, voluntary, involuntary = silence(server.pid)
        idle = cpu == voluntary == involuntary == 0
        print('PASS' if idle else 'FAIL', 'clock-detached-minute', f'cpu-ns={cpu}',
              f'voluntary={voluntary}', f'involuntary={involuntary}', flush=True)
        image = subprocess.run([peer, '--clock-view', env['WARREN_RUNTIME_DIR'], 'tick'], cwd=base,
                               env=env, stdin=subprocess.DEVNULL, timeout=75)
        require(image.returncode in (0, 1), 'image or timing fixture failed')
        return 0 if idle and image.returncode == 0 else 1
    finally:
        if server.poll() is None:
            rig.run([warren, 'kill-server'], env, base)
        require(server.wait(timeout=8) == 0, 'server did not stop cleanly')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        raise SystemExit(check(str(Path(sys.argv[1]).resolve()), str(Path(sys.argv[2]).resolve()), Path(tmp) / 'clock'))
