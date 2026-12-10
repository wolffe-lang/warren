#!/usr/bin/env python3
"""An empty-store, pre-repair oracle build and its offline pin inspection.

The caller supplies the engine, CPU block, source checkout and work directory.
This never fetches source or uses the engine's normal image store. The source
order note and observed first apt URI are separate facts, not an invented
runtime trace of the source-file rewrite.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse

TARGET = 'da41900ed6f0095d65da001dd9e72a066342d54c'
ORIGIN = 'https://github.com/wolffe-lang/warren.git'
EXPECTED_CERT = '20260816ubuntu0.24.04.2'
PREDICTED_LIVE_CERT = '20261130ubuntu0.24.04.1'


class PredictionMiss(ValueError):
    """A completed, measured take disagrees with its registered prediction."""


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def context():
    source = pathlib.Path(os.environ['COLD_SOURCE']).resolve()
    work = pathlib.Path(os.environ['COLD_WORK']).resolve()
    rig = pathlib.Path(os.environ.get('GAUNTLET_RIG_DIR') or os.environ['COLD_RIG']).resolve()
    real = pathlib.Path(os.environ['COLD_ENGINE_REAL'])
    cpus = os.environ['COLD_CPUS']
    network = os.environ['COLD_BUILD_NETWORK']
    require(source.is_dir() and real.is_absolute() and real.is_file(), 'source or absolute engine path missing')
    require(re.fullmatch(r'[0-9,-]+', cpus) is not None, 'CPU list is not explicit')
    ipv4_pasta = re.fullmatch(r'pasta:--ipv4-only(?:,--outbound-if4,[A-Za-z0-9_.-]+)?', network)
    require(ipv4_pasta is not None,
            'the build needs IPv4-only pasta with an optional explicit outbound IPv4 interface')
    require(work != source and source not in work.parents and work not in source.parents,
            'work and source must be separate directories')
    return source, work, rig, real, cpus, network


def git(source, *args):
    return subprocess.check_output(['git', '-C', str(source), *args], text=True).strip()


def check_source(source):
    require(git(source, 'rev-parse', 'HEAD') == TARGET, 'wrong source head')
    require(git(source, 'status', '--porcelain') == '', 'source checkout is dirty')
    require(git(source, 'remote', 'get-url', 'origin') == ORIGIN, 'origin is not the GitHub repository')
    return {name: digest(source / name) for name in source_inputs(source)}


def source_inputs(source):
    """The files a take holds by digest: the recipe, how it gets its packages, the pins, and the runner. A tree with
    the locked-inputs recipe gets them from its fetcher and lock (`ci/oracle-inputs`, `ci/oracle-inputs.lock`); a tree
    with the snapshot recipe, as the historical target has, from `ci/apt-retry`."""
    acquire = (('ci/oracle-inputs', 'ci/oracle-inputs.lock') if (source / 'ci/oracle-inputs.lock').exists()
               else ('ci/apt-retry',))
    return (('ci/oracle.Containerfile',) + acquire +
            ('ci/packages.txt', 'ci/oracle-binaries.lock', 'ci/oracle-image', 'tools/in-container'))


def recipe_order(text):
    # An install whose only arguments past its options are the copied files.
    local = re.search(r'\$apt install(?: +-[\w-]+(?:=\S+)?)* +/pins/debs/\*\.deb *;', text)
    if local:
        # The locked-inputs recipe: the fetched files are copied in and the install names only those files, so apt
        # reads them as local archives and acquires nothing, before or after the source switch (with or without
        # --no-download).
        copy = text.find('COPY ci/inputs/debs/')
        install = local.start()
        switch = text.find('sed -i ')
        require(copy >= 0 and switch >= 0 and copy < install, 'offline recipe: the inputs copy, the switch or the install not found')
        return dict(offline=True, copy_line=text[:copy].count('\n') + 1, install_line=text[:install].count('\n') + 1,
                    switch_line=text[:switch].count('\n') + 1, first_acquisition_before_switch=False)
    index = text.find('sh /pins/apt-retry ')
    acquire = text.find('$apt install --download-only')
    switch = text.find('sed -i ')
    require(index >= 0 and acquire >= 0 and switch >= 0, 'recipe index/package acquisition or source switch not found')
    return dict(index_line=text[:index].count('\n') + 1,
                acquisition_line=text[:acquire].count('\n') + 1,
                switch_line=text[:switch].count('\n') + 1,
                first_acquisition_before_switch=acquire < switch)


def first_uri(text):
    found = re.search(r'\b(?:Get|Hit):\d+\s+(https?://\S+)', text)
    require(found is not None, 'no real apt acquisition URI in the build log')
    return found.group(1)


def first_package(text):
    for found in re.finditer(r'\bGet:\d+\s+(https?://\S+)\s+([^\n]+)', text):
        tail = found.group(2)
        if re.search(r'\b(InRelease|Release|Packages|Translation-\S+|Sources|Contents)\b', tail):
            continue
        if re.search(r'\s\d[0-9A-Za-z.+:~_-]*\s+\[', tail):
            return dict(uri=found.group(1), line=found.group(0))
    raise ValueError('no real package archive acquisition in the build log')


def package_delta(expected, actual):
    def entries(text):
        rows = text.splitlines()
        require(len(rows) == len(set(rows)), 'duplicate inventory rows')
        parsed = dict(row.split('=', 1) for row in rows)
        require(len(parsed) == len(rows), 'duplicate package names')
        return parsed
    want, got = entries(expected), entries(actual)
    return {key: dict(expected=want.get(key), actual=got.get(key))
            for key in sorted(set(want) | set(got)) if want.get(key) != got.get(key)}


def engine_argv(real, work, args, phase, network):
    require(bool(args), 'empty engine invocation')
    operation = args[0]
    require(operation in ('info', 'images', 'ps', 'version', 'build', 'load', 'save', 'image', 'run'),
            'unsupported engine operation: ' + operation)
    if operation == 'image':
        require(len(args) > 1 and args[1] == 'inspect', 'only local image inspection is allowed')
    base = [str(real), '--root', str(work / 'store'), '--runroot', str(work / 'runroot'),
            '--storage-driver=vfs']
    if operation == 'build':
        if '--help' in args:
            return base + args
        require(phase == 'build', 'a network build was attempted outside the build step')
        require(not any(word.startswith('--network') for word in args), 'unexpected recipe network override')
        return base + ['build', '--no-cache', '--pull=always', '--layers=false', '--network=' + network] + args[1:]
    if operation == 'run':
        require(phase == 'pins', 'a container run was attempted outside offline inspection')
        require(not any(word.startswith(('--network', '--pull')) for word in args), 'unexpected run network override')
        extra = ['--network=none', '--pull=never']
        for option in ('--memory', '--memory-swap'):
            present = next((word.split('=', 1)[1] for word in args if word.startswith(option + '=')), None)
            if option in args:
                present = args[args.index(option) + 1]
            require(present is None or present == '12g', 'inspection memory and swap must both be 12g')
            if present is None:
                extra += [option, '12g']
        return base + ['run'] + extra + args[1:]
    return base + args


def engine(args):
    _, work, _, real, _, network = context()
    phase = os.environ.get('COLD_PHASE', 'dry')
    argv = engine_argv(real, work, args, phase, network)
    with (work / 'engine-calls.jsonl').open('a') as out:
        out.write(json.dumps(dict(phase=phase, argv=argv)) + '\n')
    child = subprocess.Popen(argv)
    with (work / 'engine-pids.jsonl').open('a') as out:
        out.write(json.dumps(dict(pid=child.pid, operation=args[0], phase=phase)) + '\n')
    try:
        return child.wait(timeout=6000 if args[0] == 'build' and '--help' not in args else 60)
    except subprocess.TimeoutExpired:
        # Only this recorded direct child is signalled. No process-group or
        # name-based signal is used; an exhausted hold is infrastructure.
        (work / 'deadline.json').write_text(json.dumps(dict(pid=child.pid, operation=args[0])))
        print('INFRA oracle-cold recorded engine child exceeded its deadline pid=%d' % child.pid, flush=True)
        child.send_signal(signal.SIGTERM)
        try:
            child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            child.send_signal(signal.SIGKILL)
            child.wait(timeout=30)
        return 75


def env_for(work, rig, phase):
    env = dict(os.environ, HOME=str(work / 'home'), TMPDIR=str(work / 'tmp'),
               SHELL='/bin/sh', ENV='', BASH_ENV='', COLD_RIG=str(rig), COLD_PHASE=phase,
               WARREN_ENGINE=str(rig / 'engine.sh'), WARREN_CPUS=os.environ['COLD_CPUS'],
               WARREN_MEMORY='12g', WARREN_IMAGE_CACHE=str(work / 'artifact'), WARREN_PREPARE_ONLY='1',
               XDG_CONFIG_HOME=str(work / 'home/config'), XDG_CACHE_HOME=str(work / 'home/cache'),
               CONTAINERS_STORAGE_CONF=str(work / 'storage.conf'), CONTAINERS_CONF=str(work / 'containers.conf'),
               REGISTRY_AUTH_FILE=str(work / 'auth.json'), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null')
    for name in ('CONTAINER_HOST', 'CONTAINER_CONNECTION', 'DOCKER_HOST'):
        env.pop(name, None)
    return env


def proxy_json(work, rig, *args):
    result = subprocess.run([str(rig / 'engine.sh'), *args], env=env_for(work, rig, 'dry'),
                            capture_output=True, text=True, timeout=70)
    require(result.returncode == 0, 'engine dry failed: ' + result.stdout + result.stderr)
    return json.loads(result.stdout)


def dry():
    source, work, rig, _, cpus, _ = context()
    inputs = check_source(source)
    if not work.exists():
        work.mkdir(parents=True)
        for name in ('store', 'runroot', 'artifact'):
            require(not (work / name).exists(), 'fresh store/artifact path already exists')
        (work / 'initial.json').write_text(json.dumps(dict(head=TARGET, inputs=inputs,
                                                        store_initially_absent=True, input_cache=False), indent=2))
    else:
        require((work / 'initial.json').is_file(), 'an existing work directory has no initial-state record')
    initial = json.loads((work / 'initial.json').read_text())
    require(initial['head'] == TARGET and initial['inputs'] == inputs and initial['store_initially_absent'],
            'initial state does not match the pinned source and fresh store')
    require(not (work / 'artifact/oracle-image.tar').exists() and not (work / 'build.status').exists(),
            'an image artifact or previous build is present')
    for name in ('home', 'tmp'):
        (work / name).mkdir(exist_ok=True)
    storage = '[storage]\ndriver="vfs"\ngraphroot=%s\nrunroot=%s\n' % (
        json.dumps(str(work / 'store')), json.dumps(str(work / 'runroot')))
    for name, content in (('storage.conf', storage), ('containers.conf', '[engine]\nremote=false\nevents_logger="file"\n'),
                          ('auth.json', '{"auths":{}}\n')):
        path = work / name
        if path.exists():
            require(path.read_text() == content, 'isolated engine configuration drift: ' + name)
        else:
            path.write_text(content)
    require(shutil.disk_usage(work).free >= 40 * 2 ** 30, 'less than 40 GiB free before the take')
    mem = pathlib.Path('/proc/meminfo').read_text()
    available = int(re.search(r'^MemAvailable:\s+(\d+)', mem, re.M).group(1)) * 1024
    require(available >= 16 * 2 ** 30, 'less than 16 GiB MemAvailable')
    allowed = set(os.sched_getaffinity(0))
    wanted = set()
    for part in cpus.split(','):
        ends = part.split('-')
        wanted.update(range(int(ends[0]), int(ends[-1]) + 1))
    require(allowed == wanted, 'the process is not pinned to exactly the selected block')
    info = proxy_json(work, rig, 'info', '--format=json')
    store = {key.lower(): value for key, value in info['store'].items()}
    require(pathlib.Path(store['graphroot']).resolve() == work / 'store', 'engine graph root is not isolated')
    require(pathlib.Path(store['runroot']).resolve() == work / 'runroot', 'engine run root is not isolated')
    require(store['graphdrivername'] == 'vfs', 'engine storage driver is not the explicit vfs driver')
    require(not proxy_json(work, rig, 'images', '--format=json'), 'the new store already contains images')
    require(not proxy_json(work, rig, 'ps', '-a', '--format=json'), 'the new store already contains containers')
    help_result = subprocess.run([str(rig / 'engine.sh'), 'build', '--help'],
                                 env=env_for(work, rig, 'dry'), capture_output=True, text=True, timeout=70)
    require(help_result.returncode == 0, 'build help failed')
    for option in ('--no-cache', '--pull', '--network', '--layers'):
        require(option in help_result.stdout, 'the engine lacks ' + option)
    print('PASS oracle-cold-empty-store graphroot=%s runroot=%s images=0 containers=0 input-cache=absent cpus=%s' %
          (work / 'store', work / 'runroot', cpus), flush=True)
    print('DRY oracle-cold ok', flush=True)


def source_order():
    source, work, _, _, _, _ = context()
    inputs = check_source(source)
    order = recipe_order((source / 'ci/oracle.Containerfile').read_text())
    require(order['first_acquisition_before_switch'], 'the pre-repair recipe no longer acquires before the switch')
    (work / 'source-order.json').write_text(json.dumps(dict(inputs=inputs, **order), indent=2))
    print('NOTE source-order first-acquisition-line=%d snapshot-switch-line=%d first-acquisition=before-switch basis=source-order' %
          (order['acquisition_line'], order['switch_line']), flush=True)
    for name, sha in inputs.items():
        print('NOTE source-input %s sha256=%s' % (name, sha), flush=True)
    print('PASS oracle-cold-source-order', flush=True)


def capture(argv, source, env, path):
    with path.open('w') as output:
        child = subprocess.Popen(argv, cwd=source, env=env, stdout=output, stderr=subprocess.STDOUT)
        (path.parent / (path.stem + '.pid')).write_text(str(child.pid) + '\n')
        started = time.monotonic()
        while child.poll() is None:
            print('NOTE oracle-cold %s elapsed=%ds pid=%d' % (path.stem, time.monotonic() - started, child.pid), flush=True)
            time.sleep(10)
    status = child.wait()
    print(path.read_text(), end='', flush=True)
    return status


def build():
    source, work, rig, _, _, _ = context()
    require((work / 'source-order.json').is_file(), 'source ordering has not been recorded')
    require(not (work / 'artifact/oracle-image.tar').exists() and not (work / 'build.status').exists(),
            'this is not an unused cold build')
    env = env_for(work, rig, 'build')
    tag = subprocess.check_output([sys.executable, '-I', str(source / 'ci/oracle-image'), '--print-tag'],
                                  cwd=source, env=env, text=True).strip()
    (work / 'image-tag').write_text(tag + '\n')
    status = capture([sys.executable, '-I', str(source / 'ci/oracle-image'), '--tag', tag,
                      '--cache', str(work / 'artifact')], source, env, work / 'build.log')
    if (work / 'deadline.json').exists() or status == 75:
        (work / 'build.status').write_text('75\n')
        print('INFRA oracle-cold-build deadline or fetch failure; no package-pin verdict', flush=True)
        return 75
    (work / 'build.status').write_text(str(status) + '\n')
    require(status == 0, 'cold image build failed, not a package-pin result')
    require((work / 'artifact/oracle-image.tar').is_file(), 'cold output artifact was not saved')
    build_text = (work / 'build.log').read_text()
    package = first_package(build_text)
    uri = package['uri']
    host = urllib.parse.urlparse(uri).hostname
    observed = dict(uri=uri, line=package['line'], index_uri=first_uri(build_text), host=host,
                    live_archive=host in ('archive.ubuntu.com', 'security.ubuntu.com'))
    (work / 'first-acquisition.json').write_text(json.dumps(observed, indent=2))
    print('NOTE observed-first-index-acquisition uri=%s basis=build-output' % observed['index_uri'], flush=True)
    print('NOTE observed-first-package-acquisition uri=%s live-archive=%s basis=build-output line=%s' %
          (uri, observed['live_archive'], observed['line']), flush=True)
    require(observed['live_archive'], 'first observed acquisition was not from the predicted live archive')
    print('PASS oracle-cold-build no-cache-input=1 no-layer-cache=1 fresh-store=1', flush=True)
    return 0


def pins():
    source, work, rig, _, _, _ = context()
    require((work / 'build.status').read_text().strip() == '0', 'cold build did not complete')
    require((work / 'artifact/oracle-image.tar').is_file(), 'the fresh output artifact is missing')
    result = capture(['bash', str(source / 'tools/in-container')], source,
                     env_for(work, rig, 'pins'), work / 'pins.log')
    require(not (work / 'deadline.json').exists(), 'engine deadline during inspection')
    packages = source / 'target/oracle/oracle-packages.txt'
    binaries = source / 'target/oracle/oracle-binaries.txt'
    require(packages.is_file() and binaries.is_file(), 'the real pin entry point did not read both inventories')
    delta = package_delta((source / 'ci/packages.txt').read_text(), packages.read_text())
    same_binaries = binaries.read_bytes() == (source / 'ci/oracle-binaries.lock').read_bytes()
    observation = dict(status=result, packages=delta, binaries_match=same_binaries,
                       inventories=dict(packages=digest(packages), binaries=digest(binaries)))
    (work / 'pins.json').write_text(json.dumps(observation, indent=2))
    print('NOTE actual-package-delta ' + json.dumps(delta, sort_keys=True), flush=True)
    if result == 0 and not delta and same_binaries:
        print('PASS oracle-cold-package-pin unchanged package and binary pins', flush=True)
        return 0
    require(result == 1 and 'the package list is not the pin' in (work / 'pins.log').read_text(),
            'pin inspection failed for something other than the package comparison')
    print('FAIL oracle-cold-package-pin packages=%s binaries-match=%s' %
          (json.dumps(delta, sort_keys=True), same_binaries), flush=True)
    return 1


def record_result(text):
    lines = text.splitlines()
    require(lines and lines[0].startswith('RECORD repo=warren head=' + TARGET + ' ') and
            ' keep-going=1 preflight=ok' in lines[0], 'record head or heavy preflight is wrong')
    names = ['oracle-cold-source-order', 'oracle-cold-build', 'oracle-cold-package-pin']
    starts = [(i, line[6:]) for i, line in enumerate(lines) if line.startswith('START ')]
    ends = [(i, re.fullmatch(r'END (\S+) exit=(\d+) secs=\d+(?:\.\d+)?', line))
            for i, line in enumerate(lines) if line.startswith('END ')]
    require([name for _, name in starts] == names and len(ends) == 3 and all(match for _, match in ends),
            'record did not run exactly the three planned steps')
    require([(match[1], int(match[2])) for _, match in ends] == list(zip(names, [0, 0, 1])),
            'record END verdicts do not match the predicted red')
    for index, ((start, _), (end, _)) in enumerate(zip(starts, ends)):
        require(start < end and (index == 0 or ends[index - 1][0] < start), 'nested or out-of-order steps')
    require(not any(line.startswith(('SKIP ', 'CARRY ', 'RESUMED ')) for line in lines),
            'an incomplete or resumed take is not this cold witness')
    failures = [(i, line) for i, line in enumerate(lines) if line.startswith('FAIL ')]
    require(len(failures) == 2 and failures[0][1] == 'FAIL oracle-image: the package list is not the pin' and
            failures[1][1].startswith('FAIL oracle-cold-package-pin '), 'unexpected or missing named failure')
    require(all(starts[2][0] < i < ends[2][0] for i, _ in failures), 'failure outside the pin step')
    require(lines[-1].startswith('RECORD-END worst=1 steps=3 end='), 'record footer does not match END verdicts')


def verify():
    _, work, _, _, _, _ = context()
    out = pathlib.Path(os.environ['COLD_OUT'])
    require((out / 'dry.exit').read_text().strip() == '0' and (out / 'take.exit').read_text().strip() == '1',
            'dry/take markers do not match the predicted raw exits')
    record_result((out / 'cold.record').read_text())
    initial = json.loads((work / 'initial.json').read_text())
    order = json.loads((work / 'source-order.json').read_text())
    observed = json.loads((work / 'first-acquisition.json').read_text())
    result = json.loads((work / 'pins.json').read_text())
    require(initial['store_initially_absent'] and not initial['input_cache'], 'store/cache provenance is wrong')
    require(order['first_acquisition_before_switch'] and observed['live_archive'], 'acquisition evidence does not match')
    require((work / 'build.status').read_text().strip() == '0', 'build did not succeed')
    require(not (work / 'deadline.json').exists(), 'a deadline is not a code verdict')
    expected = {'ca-certificates': dict(expected=EXPECTED_CERT, actual=PREDICTED_LIVE_CERT)}
    calls = [json.loads(line) for line in (work / 'engine-calls.jsonl').read_text().splitlines()]
    builds = [row for row in calls if 'build' in row['argv'] and '--help' not in row['argv']]
    require(len(builds) == 1 and builds[0]['phase'] == 'build', 'the take did not contain exactly one cold build')
    require('--no-cache' in builds[0]['argv'] and '--pull=always' in builds[0]['argv'], 'cold flags are absent')
    runs = [row for row in calls if 'run' in row['argv']]
    require(len(runs) == 2 and all(row['phase'] == 'pins' and '--network=none' in row['argv'] and
                                 '--pull=never' in row['argv'] and '--memory-swap' in row['argv'] for row in runs),
            'the two inventory reads were not offline and bounded')
    require(any('load' in row['argv'] and row['phase'] == 'pins' for row in calls), 'fresh artifact was not loaded')
    if not (result['status'] == 1 and result['packages'] == expected and result['binaries_match']):
        raise PredictionMiss('the exact predicted certificate-only red was not observed: ' + json.dumps(result, sort_keys=True))
    print('COLD-WITNESS EXPECTED-RED certificate-only exact-version binaries=match first-acquisition=live-before-switch', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('dry', 'source-order', 'build', 'pins', 'verify', 'engine'))
    parser.add_argument('arguments', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.mode == 'engine':
            return engine(args.arguments)
        action = {'dry': dry, 'source-order': source_order, 'build': build, 'pins': pins, 'verify': verify}[args.mode]
        return action() or 0
    except PredictionMiss as error:
        print('FAIL oracle-cold-prediction-miss ' + str(error), flush=True)
        return 1
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('INFRA oracle-cold-' + args.mode + ' ' + str(error), flush=True)
        return 75


if __name__ == '__main__':
    raise SystemExit(main())
