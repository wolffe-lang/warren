#!/usr/bin/env python3
"""Hold the terminal-safe JSON listing and Warren's own get decoder."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools' / 'session'))
from pane_memory import env_for, scratch, spawn_warren, wait_socket  # noqa: E402

C1 = ''.join(chr(code) for code in range(0x80, 0xa0))
SESSION = 'session-' + C1[:16] + 'é'
TAB = 'tab-' + C1[16:] + ' €🐺"\\'


def terminal_json(wire):
    text = wire.decode('utf-8', errors='strict')
    value = json.loads(text, strict=True)
    # RFC JSON accepts these scalars. The terminal-safe wire profile does not.
    for char in text:
        if 0x80 <= ord(char) <= 0x9f:
            raise ValueError(f'raw C1 U+{ord(char):04X} on the listing wire')
    return value


def quoted(value):
    text = json.dumps(value, ensure_ascii=False)
    return ''.join(f'\\u{ord(c):04x}' if c in C1 else c for c in text).encode()


def get_word(value):
    return ''.join(''.join(f'\\x{b:02x}' for b in c.encode()) if c in C1 else c.replace('\\', '\\\\')
                   for c in value).encode()


def self_test():
    sample = {'name': '\u0080\u009fé €🐺'}
    raw = b'{"name":' + json.dumps(sample['name'], ensure_ascii=False).encode() + b'}'
    assert json.loads(raw, strict=True) == sample
    try:
        terminal_json(raw)
    except ValueError as error:
        assert str(error) == 'raw C1 U+0080 on the listing wire'
    else:
        raise AssertionError('terminal-safe reader accepted raw C1')
    safe = '{"name":"\\u0080\\u009fé €🐺"}'.encode()
    assert terminal_json(safe) == sample and b'{"name":' + quoted(sample['name']) + b'}' == safe
    print('PASS list-json-c1-parser accepts escaped C1 and refuses raw C1 in otherwise valid JSON')


def live(warren):
    warren = str(Path(warren).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix='j', dir=ROOT / 'target' / 'tmp') as directory:
        base = Path(directory) / 'case'
        scratch(base)
        # A short relative socket path works even from a deep checkout.
        env = dict(env_for(base, 80, 24), WARREN_RUNTIME_DIR='run')

        def call(*args):
            proc = subprocess.run([warren, *args], env=env, cwd=base, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=8)
            if proc.returncode or proc.stderr:
                raise RuntimeError(f'{args[0]} exit={proc.returncode} stderr={proc.stderr!r}')
            return proc.stdout

        server = spawn_warren(warren, env, base)
        try:
            wait_socket(server, base)
            call('new', '-d', '-s', 'base-session')
            call('rename-tab', '-t', 'p1', 'base-tab')
            baseline = call('list', '--json')
            for token in (b'"name":"base-session"', b'"name":"base-tab"'):
                assert baseline.count(token) == 1, 'missing named baseline field'
            call('rename-session', '-t', 'p1', SESSION)
            call('rename-tab', '-t', 'p1', TAB)
            wire = call('list', '--json')
            listing = terminal_json(wire)
            expected = baseline.replace(b'"name":"base-session"', b'"name":' + quoted(SESSION))
            expected = expected.replace(b'"name":"base-tab"', b'"name":' + quoted(TAB))
            assert wire == expected, 'bytes other than the two name fields changed, or wrong escape'
            assert wire.count(b'\\u00') - baseline.count(b'\\u00') == 32, 'the 32 C1 scalars did not produce 32 escapes'
            assert listing['schema'] == 3 and len(listing['sessions']) == 1, 'unexpected listing shape'
            session = listing['sessions'][0]
            assert session['name'] == SESSION and session['tabs'][0]['name'] == TAB, 'decoded names changed'
            assert call('get', '-t', 'p1', 'session.name', 'tab.name') == (
                get_word(SESSION) + b'\n' + get_word(TAB) + b'\n'), 'get changed the decoded name bytes'
        finally:
            if server.poll() is None:
                try:
                    call('kill-server')
                    assert server.wait(timeout=8) == 0, 'server did not exit cleanly'
                finally:
                    if server.poll() is None:
                        server.kill()
                        server.wait(timeout=5)
    print('PASS list-json-c1 32 lowercase escapes and unchanged decoded get fields')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--self-test', action='store_true')
    group.add_argument('--warren')
    args = parser.parse_args()
    try:
        self_test() if args.self_test else live(args.warren)
    except (AssertionError, KeyError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        name = 'list-json-c1-parser' if args.self_test else 'list-json-c1'
        print(f'FAIL {name}: {ascii(str(error))[1:-1]}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
