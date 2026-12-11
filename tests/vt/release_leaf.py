#!/usr/bin/env python3
"""release-leaf: the release build the linux gate makes is what it says.

  tests/vt/release_leaf.py BINARY      the leaf, on the release build (Linux, the oracle image)
  tests/vt/release_leaf.py --self-test the leaf's own plants, on any host

BINARY must be warren's release build from this tree:
- `BINARY --version` prints the package manifest's version, as version-flag reads the native build.
- Its ELF `.comment` section names the clang toolchain the release-builder image pins (17.0.6: clang's identifier or
  its linker's). The native tier is built without clang, so a native build here is refused by name.
- It runs here, in the oracle image, where tools/release-build's binary is measured: its libc and every library it
  needs resolve, or the version line does not print.
- It serves a session: a server started in a scratch home (pane_memory.py's layout) makes its socket,
  `new -d -s leaf` makes a detached session that `list-sessions` shows at 80x24, and `kill-server` ends the server
  within 8 s.

It prints one PASS or FAIL line and exits 1 on a FAIL. It measures nothing; the timing rows that hold the release
build run after it.
"""
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests' / 'vt'))
sys.path.insert(0, str(ROOT / 'tools' / 'session'))
import version_flag  # noqa: E402
import pane_memory as pm  # noqa: E402

TOOLCHAIN = re.compile(r'\bclang version 17\.0\.6\b|\bLLD 17\.0\.6\b')


def comment_strings(binary):
    """The strings of BINARY's ELF .comment section, read by readelf (binutils, in the oracle image)."""
    out = subprocess.run(['readelf', '-p', '.comment', str(binary)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, 'release-leaf-readelf exit %d: %s' % (out.returncode, ' '.join(out.stderr.split())[:160])
    return [m.group(1).strip() for m in re.finditer(r'^\s*\[\s*[0-9a-f]+\]\s+(.*)$', out.stdout, re.M)]


def names_toolchain(strings):
    """True when a .comment string names the pinned clang toolchain (17.0.6)."""
    return any(TOOLCHAIN.search(s) for s in strings)


def session_listed(text, name):
    """True when `list-sessions` output shows session NAME at 80x24."""
    return any(line.startswith('%s: 80x24 ' % name) for line in text.splitlines())


def serves_session(binary, base):
    pm.scratch(base)
    env = pm.env_for(base, 80, 24)
    server = pm.spawn_warren(str(binary), env, base)
    why = ''
    try:
        pm.wait_socket(server, base)
        pm.run([str(binary), 'new', '-d', '-s', 'leaf'], env, base)
        listed = pm.run([str(binary), 'list-sessions'], env, base)
        if not session_listed(listed, 'leaf'):
            why = 'release-leaf-session-not-listed: %r' % listed[:160]
    finally:
        subprocess.run([str(binary), 'kill-server'], env=env, cwd=base, capture_output=True, timeout=10)
        try:
            server.wait(timeout=8)
        except subprocess.TimeoutExpired:
            server.send_signal(signal.SIGTERM)
            server.wait(timeout=8)
            why = why or 'release-leaf-server-outlived-kill-server'
    assert not why, why


def check(root, binary, base):
    assert Path(binary).is_file(), 'release-leaf-binary-missing %s' % binary
    version = version_flag.manifest_version(root)
    out = subprocess.run([str(binary), '--version'], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout == 'warren %s\n' % version, \
        'release-leaf-version manifest=%s status=%d printed=%r' % (version, out.returncode, out.stdout)
    strings = comment_strings(binary)
    assert names_toolchain(strings), 'release-leaf-not-the-release-tier .comment=%s' % strings
    serves_session(binary, base)
    return version, strings


def self_test():
    release = ['GCC: (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0', 'Ubuntu clang version 17.0.6 (9ubuntu1)',
               'Linker: Ubuntu LLD 17.0.6']
    cases = [
        ('release-comment', names_toolchain(release), True),
        ('linker-alone', names_toolchain(['Linker: Ubuntu LLD 17.0.6']), True),
        ('gcc-alone', names_toolchain(['GCC: (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0']), False),
        ('other-clang', names_toolchain(['Ubuntu clang version 18.1.3 (1ubuntu1)', 'Linker: Ubuntu LLD 18.1.3']), False),
        ('no-comment', names_toolchain([]), False),
        ('session-listed', session_listed('leaf: 80x24 (0 attached)\n', 'leaf'), True),
        ('other-session', session_listed('work: 80x24 (0 attached)\n', 'leaf'), False),
        ('other-size', session_listed('leaf: 160x50 (0 attached)\n', 'leaf'), False),
    ]
    bad = [name for name, got, want in cases if got != want]
    with tempfile.TemporaryDirectory() as t:
        try:
            check(ROOT, Path(t) / 'absent', Path(t) / 'scratch')
            bad.append('missing-binary')
        except AssertionError as e:
            if 'release-leaf-binary-missing' not in str(e):
                bad.append('missing-binary')
        exe = Path(t) / 'old'
        exe.write_text('#!/bin/sh\necho "warren 0.0.0"\n')
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        try:
            check(ROOT, exe, Path(t) / 'scratch')
            bad.append('wrong-version')
        except AssertionError as e:
            if 'release-leaf-version' not in str(e):
                bad.append('wrong-version')
    bad += record_cases()
    assert not bad, 'release-leaf-self-test: %s' % ' '.join(bad)
    print('PASS release-leaf-self-test cases=%d' % (len(cases) + 2 + len(RECORD_CASES)))


RECORD_CASES = ('release-record', 'native-linked-through-lld', 'record-not-this-binary', 'timings-not-this-record',
                'failed-build', 'no-record')


def record_cases():
    """The release record's plants: a native build linked through lld (its .comment names LLD 17.0.6, as a release
    build's does) carries the compiler's own `tier: native` and must be refused; so must a record that is not the
    binary's, or not the timings', a failed build, and no record at all."""
    import hashlib
    import json
    tier_of = globals().get('release_tier')
    bad = []
    with tempfile.TemporaryDirectory() as t:
        def made(name, tier='release', success=True, binary_sha=None, timings_sha=None, record=True):
            exe = Path(t) / name
            exe.write_bytes(b'\x7fELF stand-in ' + name.encode())
            timings = json.dumps({'schema': 'wolf-build-timings/1', 'builds': [
                {'command': 'build', 'tier': tier, 'success': success, 'units': 1, 'reused': 0, 'seconds': 1.0,
                 'rows': []}]}).encode()
            Path(str(exe) + '.timings.json').write_bytes(timings)
            if record:
                Path(str(exe) + '.record').write_text('warren-release-record 1\nbinary-sha256 %s\ntimings-sha256 %s\n' % (
                    binary_sha or hashlib.sha256(exe.read_bytes()).hexdigest(),
                    timings_sha or hashlib.sha256(timings).hexdigest()))
            return exe
        plants = [
            ('release-record', made('release'), None),
            ('native-linked-through-lld', made('native-lld', tier='native'), 'release-leaf-not-the-release-tier'),
            ('record-not-this-binary', made('swapped', binary_sha='0' * 64), 'release-leaf-record-not-this-binary'),
            ('timings-not-this-record', made('retimed', timings_sha='0' * 64), 'release-leaf-record-not-these-timings'),
            ('failed-build', made('failed', success=False), 'release-leaf-not-the-release-tier'),
            ('no-record', made('bare', record=False), 'release-leaf-no-release-record'),
        ]
        for name, exe, want in plants:
            try:
                got = tier_of(exe) if tier_of else None
                if want is not None or tier_of is None:
                    bad.append(name)
            except AssertionError as e:
                if want is None or want not in str(e):
                    bad.append(name)
    return bad


def main():
    if sys.argv[1:] == ['--self-test']:
        try:
            self_test()
        except AssertionError as e:
            print('FAIL %s' % e)
            return 1
        return 0
    if len(sys.argv) != 2:
        print('usage: release_leaf.py BINARY | --self-test')
        return 2
    base = Path(tempfile.mkdtemp(prefix='release-leaf-'))
    try:
        version, strings = check(ROOT, sys.argv[1], base)
    except (AssertionError, RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        print('FAIL release-leaf: %s' % ' '.join(str(e).split())[:300])
        return 1
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print('PASS release-leaf version=%s toolchain=%s session=leaf 80x24' % (
        version, ' | '.join(s for s in strings if TOOLCHAIN.search(s))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
