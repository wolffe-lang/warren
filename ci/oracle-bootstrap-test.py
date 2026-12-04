#!/usr/bin/env python3
"""Network-free bootstrap and restored-image boundaries.

The recipe-order row is deliberately a recipe contract, not an image build.
The digest row executes the bootstrap unpacker with a corrupt archive and
controlled unpack/network tools. The cache row invokes the real tag command
on copied inputs. The inventory row drives tools/in-container with a restored
fake image; it does not replace the cold Linux image build.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
INPUTS = ('.dockerignore', 'ci/oracle-image', 'ci/oracle.Containerfile', 'ci/apt-retry',
          'ci/packages.txt', 'ci/oracle-binaries.lock', 'tools/in-container')


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def isolated_env(work):
    home = work / 'home'
    home.mkdir(exist_ok=True)
    return dict(PATH=os.environ.get('PATH', '/usr/bin:/bin'), SHELL='/bin/sh',
                HOME=str(home), ENV='', BASH_ENV='', LC_ALL='C', TZ='UTC',
                TMPDIR=str(work))


def replica(work):
    root = work / 'repo'
    for name in INPUTS:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    if (ROOT / 'ci/build-network.py').is_file():
        shutil.copy2(ROOT / 'ci/build-network.py', root / 'ci/build-network.py')
    if (ROOT / 'ci/bootstrap').is_dir():
        shutil.copytree(ROOT / 'ci/bootstrap', root / 'ci/bootstrap')
    return root


def instructions():
    result, current = [], ''
    for line in (ROOT / 'ci/oracle.Containerfile').read_text().splitlines():
        if not current and (not line.strip() or line.lstrip().startswith('#')):
            continue
        continuation = line.rstrip().endswith('\\')
        current += line.rstrip()[:-1] + ' ' if continuation else line
        if not continuation:
            result.append(current.strip())
            current = ''
    require(not current, 'unterminated recipe instruction')
    return result


def snapshot_only():
    recipe = instructions()
    commands = '\n'.join(line[4:] for line in recipe if line.startswith('RUN '))
    fetch = commands.find('sh /pins/apt-retry ')
    snapshot = commands.find('https://snapshot.ubuntu.com/ubuntu/')
    require(fetch >= 0 and snapshot >= 0 and fetch > snapshot,
            'first package acquisition precedes the snapshot source switch')
    unpack = commands.find('/pins/bootstrap/unpack')
    require(0 <= unpack < snapshot,
            'the verified local certificate unpack must precede the source switch and first fetch')
    require(any(re.fullmatch(r'COPY\s+ci/bootstrap/?\s+/pins/bootstrap/?', line) for line in recipe),
            'the recipe must copy the committed bootstrap directory')
    require('ca-certificates' in commands[snapshot:],
            'the installed certificate package must come from the snapshot too')


def snapshot_package_pin():
    # Complete measured inventory, not a filtered certificate exception.
    measured = (ROOT / 'tests/ci/snapshot-package-inventory.txt').read_bytes()
    expected = '897116d199d644d6f38b9beb5913920ca3573a2a9477b7c8ece242ce9d9a36a4'
    require(hashlib.sha256(measured).hexdigest() == expected, 'measured snapshot inventory fixture drift')
    require((ROOT / 'ci/packages.txt').read_bytes() == measured,
            'runtime inventory differs from the complete measured snapshot inventory (.1 certificate required)')
    manifest = tomllib.loads((ROOT / 'warren-oracle.toml').read_text())
    require(manifest['container']['packages_sha256'] == expected, 'runtime inventory manifest digest differs')


def no_live_archive():
    guard = ROOT / 'ci/build-network.py'
    require(guard.is_file(), 'the every-RUN live-archive guard is absent')
    recipe = (ROOT / 'ci/oracle.Containerfile').read_text()
    with tempfile.TemporaryDirectory(prefix='oracle-network-') as temp:
        work = pathlib.Path(temp)
        for host in ('archive.ubuntu.com', 'security.ubuntu.com'):
            # A real one-fetch recipe break, including in a later RUN.
            for before in (False, True):
                fetch = "RUN printf 'deb http://%s/ubuntu noble main\\n' > /etc/apt/sources.list.d/live.list && apt-get update\n" % host
                path = work / ('before.Containerfile' if before else 'after.Containerfile')
                path.write_text(fetch + recipe if before else recipe + '\n' + fetch)
                bad = subprocess.run([sys.executable, '-I', str(guard), '--recipe', str(path)],
                                     cwd=work, env=isolated_env(work), capture_output=True, text=True, timeout=15)
                require(bad.returncode == 1 and 'FAIL oracle-no-live-archive' in bad.stdout,
                        'a live fetch in a build step escaped the guard: ' + bad.stdout + bad.stderr)
            log = work / 'build.log'
            log.write_text('Get:1 https://%s/ubuntu noble InRelease [100 kB]\n' % host)
            bad_log = subprocess.run([sys.executable, '-I', str(guard), '--log', str(log)],
                                     cwd=work, env=isolated_env(work), capture_output=True, text=True, timeout=15)
            require(bad_log.returncode == 1 and 'FAIL oracle-no-live-archive' in bad_log.stdout,
                    'a live acquisition in build output escaped the guard')
        good = subprocess.run([sys.executable, '-I', str(guard), '--recipe', str(ROOT / 'ci/oracle.Containerfile')],
                              cwd=work, env=isolated_env(work), capture_output=True, text=True, timeout=15)
        require(good.returncode == 0, good.stdout + good.stderr)


def digest_guard():
    source = ROOT / 'ci/bootstrap'
    archives = sorted(source.glob('*.deb'))
    require(len(archives) == 1 and (source / 'SHA256SUMS').is_file() and (source / 'unpack').is_file(),
            'the committed bootstrap archive, SHA256SUMS and unpack guard are absent or ambiguous')
    archive = archives[0]
    expected = hashlib.sha256(archive.read_bytes()).hexdigest()
    require((source / 'SHA256SUMS').read_text().split() == [expected, archive.name],
            'the bootstrap manifest does not name exactly the pinned archive and its digest')
    with tempfile.TemporaryDirectory(prefix='oracle-bootstrap-') as temp:
        work = pathlib.Path(temp)
        local = work / 'bootstrap'
        shutil.copytree(source, local)
        tools = work / 'bin'
        tools.mkdir()
        calls = work / 'calls'
        stub = tools / 'blocked-tool'
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$0 $*" >> "$BOOTSTRAP_CALLS"\nexit 71\n')
        stub.chmod(0o755)
        for tool in ('dpkg-deb', 'apt-get', 'curl', 'wget'):
            shutil.copy2(stub, tools / tool)
        # The base image has sha256sum. On hosts with only shasum, expose
        # its compatible check mode without changing the unpacker's command.
        if shutil.which('sha256sum') is None:
            shasum = shutil.which('shasum')
            require(shasum is not None, 'neither sha256sum nor shasum is available')
            hash_tool = tools / 'sha256sum'
            hash_tool.write_text('#!/bin/sh\nexec ' + shlex.quote(shasum) + ' -a 256 "$@"\n')
            hash_tool.chmod(0o755)
        env = isolated_env(work)
        env.update(PATH=str(tools) + os.pathsep + env['PATH'], BOOTSTRAP_CALLS=str(calls))
        original = (local / archive.name).read_bytes()
        require(original, 'the archive is empty')
        corrupt = bytes([original[0] ^ 1]) + original[1:]
        (local / archive.name).write_bytes(corrupt)
        argv = ['/bin/sh', str(local / 'unpack'), str(local), str(work / 'certs')]
        bad = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, timeout=15)
        require(bad.returncode != 0, 'a corrupt bootstrap archive was accepted')
        if calls.exists():
            raise AssertionError('a corrupt archive reached unpacking or a network command: ' + calls.read_text())
        require(not (work / 'certs').exists(), 'the corrupt archive created an extraction directory')
        require('FAILED' in bad.stdout + bad.stderr or 'digest' in (bad.stdout + bad.stderr).lower(),
                'the corruption was not identified as a digest failure: ' + bad.stdout + bad.stderr)
        # A correct digest must reach the unpack stand-in. An unconditional
        # failure is not a working digest guard.
        (local / archive.name).write_bytes(original)
        good = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, timeout=15)
        require(good.returncode == 71 and calls.exists(), 'the valid-digest control never reached the unpack stand-in')
        lines = calls.read_text().splitlines()
        require(len(lines) == 1 and 'dpkg-deb' in lines[0], 'the valid control ran an unexpected tool: ' + repr(lines))


def tag(root, work):
    result = subprocess.run([sys.executable, '-I', str(root / 'ci/oracle-image'), '--print-tag'],
                            cwd=work, env=isolated_env(work), capture_output=True, text=True, timeout=15)
    require(result.returncode == 0, 'the real tag command failed: ' + result.stdout + result.stderr)
    return result.stdout.strip()


def cache_key():
    problems = []
    with tempfile.TemporaryDirectory(prefix='oracle-key-') as temp:
        work = pathlib.Path(temp)
        root = replica(work)
        bootstrap = root / 'ci/bootstrap'
        bootstrap.mkdir(exist_ok=True)
        archives = sorted(bootstrap.glob('*.deb'))
        payload = archives[0] if archives else bootstrap / 'certificates.deb'
        if not payload.exists():
            payload.write_bytes(b'bootstrap cache-key fixture\n')
        original = payload.read_bytes()
        mode = stat.S_IMODE(payload.stat().st_mode)
        before = tag(root, work)
        payload.write_bytes(original + b'changed\n')
        if tag(root, work) == before:
            problems.append('changing bootstrap archive bytes leaves the tag unchanged')
        payload.write_bytes(original)
        require(tag(root, work) == before, 'restoring the bytes did not restore the tag')
        payload.chmod(mode ^ stat.S_IXUSR)
        if tag(root, work) == before:
            problems.append('changing only bootstrap permission bits leaves the tag unchanged')
        payload.chmod(mode)
        require(tag(root, work) == before, 'restoring permission bits did not restore the tag')
    workflow = (ROOT / '.github/workflows/ci.yml').read_text()
    key = 'key: warren-oracle-image-${{ steps.oracle-key.outputs.tag }}'
    if workflow.count(key) != 2:
        problems.append('image and Linux cache restores do not both use the mode-aware tag output')
    if workflow.count('id: oracle-key') != 2:
        problems.append('both image jobs need the same real tag command before restoring the cache')
    require(not problems, '; '.join(problems))


ENGINE = '''import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ['ENGINE_CALLS'], 'a') as out:
    out.write(json.dumps(args) + '\\n')
if args[0] == 'load':
    raise SystemExit(0)
if args[:2] == ['image', 'inspect']:
    print('sha256:restored-fixture')
    raise SystemExit(0)
if args[0] == 'run':
    path = args[-1]
    if path not in ['/opt/oracle-packages.txt', '/opt/oracle-binaries.txt']:
        raise SystemExit(72)
    name = path.rsplit('/', 1)[1]
    text = (pathlib.Path(os.environ['ENGINE_PINS']) / name).read_text()
    if (os.environ['ENGINE_WRONG'] == 'package' and name == 'oracle-packages.txt') or (os.environ['ENGINE_WRONG'] == 'binary' and name == 'oracle-binaries.txt'):
        text += 'unexpected-fixture=0\\n'
    print(text, end='')
    raise SystemExit(0)
raise SystemExit(73)
'''


def restored_image_boundary():
    with tempfile.TemporaryDirectory(prefix='oracle-inventory-') as temp:
        work = pathlib.Path(temp)
        root = replica(work)
        pins = work / 'pins'
        pins.mkdir()
        shutil.copy2(ROOT / 'ci/packages.txt', pins / 'oracle-packages.txt')
        shutil.copy2(ROOT / 'ci/oracle-binaries.lock', pins / 'oracle-binaries.txt')
        engine_code = work / 'engine.py'
        engine_code.write_text(ENGINE)
        engine = work / 'engine'
        engine.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -I ' + shlex.quote(str(engine_code)) + ' "$@"\n')
        engine.chmod(0o755)
        cache = work / 'cache'
        cache.mkdir()
        (cache / 'oracle-image.tar').write_text('restored fixture\n')
        for wrong, reason in (('package', 'the package list is not the pin'),
                              ('binary', 'a binary is not the pin'), ('none', '')):
            calls = work / ('calls-' + wrong)
            env = isolated_env(work)
            env.update(WARREN_ENGINE=str(engine), WARREN_MEMORY='6g', WARREN_CPUS='0',
                       WARREN_PREPARE_ONLY='1', WARREN_IMAGE_CACHE=str(cache),
                       ENGINE_PINS=str(pins), ENGINE_CALLS=str(calls), ENGINE_WRONG=wrong)
            result = subprocess.run(['/bin/bash', str(root / 'tools/in-container')],
                                    cwd=work, env=env, capture_output=True, text=True, timeout=20)
            output = result.stdout + result.stderr
            commands = [json.loads(line) for line in calls.read_text().splitlines()]
            require(any(argv[0] == 'load' for argv in commands), 'the fixture did not restore a cached image')
            require(all(argv[0] != 'build' for argv in commands), 'the restored-image row unexpectedly built an image')
            if wrong == 'none':
                require(result.returncode == 0 and 'PASS oracle-binary-and-package-pins' in output,
                        'the exact-pin control failed: ' + output)
            else:
                require(result.returncode == 1 and reason in output,
                        wrong + ' mismatch was accepted or failed for a different reason: ' + output)
                require('PASS oracle-binary-and-package-pins' not in output,
                        wrong + ' mismatch printed the pin success line')


ROWS = {'oracle-bootstrap-snapshot-only': snapshot_only,
        'oracle-snapshot-package-pin': snapshot_package_pin,
        'oracle-no-live-archive': no_live_archive,
        'oracle-bootstrap-bad-digest': digest_guard,
        'oracle-bootstrap-cache-key': cache_key,
        'oracle-image-pin-mismatch': restored_image_boundary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rows', nargs='*')
    args = parser.parse_args()
    for name in args.rows:
        if name not in ROWS:
            parser.error('unknown row: ' + name)
    selected = args.rows or list(ROWS)
    failed = 0
    for name in selected:
        try:
            ROWS[name]()
        except (AssertionError, OSError, subprocess.SubprocessError) as error:
            print('FAIL ' + name + ' ' + str(error), flush=True)
            failed += 1
        else:
            print('PASS ' + name, flush=True)
    print('ORACLE-BOOTSTRAP rows=%d failed=%d' % (len(selected), failed), flush=True)
    return int(failed != 0)


if __name__ == '__main__':
    raise SystemExit(main())
