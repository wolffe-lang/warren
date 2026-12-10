#!/usr/bin/env python3
"""Fixed-head cold/restored image proof and an offline Linux gate.

The older red witness stays unchanged. Its engine isolation and source checks
are reused with an explicit expected head, while these verdicts require the
complete declared runtime package/binary pins rather than an accepted difference.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys

_COMMON = None


def require(ok, why):
    if not ok:
        raise ValueError(why)


def rig():
    return pathlib.Path(os.environ.get('COLD_RIG', pathlib.Path(__file__).resolve().parent)).resolve()


def common():
    global _COMMON
    if _COMMON is None:
        spec = importlib.util.spec_from_file_location('oracle_witness_common', rig().parent / 'oracle-cold/cold.py')
        _COMMON = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_COMMON)
    head = os.environ['COLD_SOURCE_HEAD']
    require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'expected source head is not a full commit')
    _COMMON.TARGET = head
    return _COMMON


def ctx():
    return common().context()


def sha(path):
    return common().digest(path)


def load_image(source):
    from importlib.machinery import SourceFileLoader
    loader = SourceFileLoader('fixed_oracle_image', str(source / 'ci/oracle-image'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def inputs(source):
    image = load_image(source)
    names = image.recipe_inputs() + ('ci/packages.txt', 'ci/oracle-binaries.lock', 'wolf-toolchain.toml')
    return dict(head=os.environ['COLD_SOURCE_HEAD'], tag=image.tag(),
                files=[dict(path=name, mode=format((source / name).stat().st_mode & 0o777, '04o'), sha256=sha(source / name))
                       for name in names])


def require_reuse_inputs(prior, current, producer):
    require(prior == producer['inputs'] and prior['head'] == producer['head'], 'producer identity changed')
    expected = json.loads(json.dumps(prior['files']))
    pins = [item for item in expected if item['path'] == 'ci/packages.txt']
    require(len(pins) == 1 and pins[0]['sha256'] ==
            '8eaab4f45f24f764fa32d47d571dccb60bb579da433341f1d1f439dd278f7622', 'unexpected original runtime pin')
    pins[0]['sha256'] = '897116d199d644d6f38b9beb5913920ca3573a2a9477b7c8ece242ce9d9a36a4'
    require(current['files'] == expected and current['tag'] == prior['tag'],
            'producer input names, bytes, modes or non-approved acceptance pins changed; fresh cold build required')


def primary_pin_name(work):
    return 'imported-pins' if (work / 'producer-origin.json').exists() else 'cold-pins'


def verify_producer(source, work):
    producer = json.loads((rig() / 'producer.json').read_text())
    evidence = work / 'producer-evidence'
    require(sha(work / 'producer-origin.json') == sha(rig() / 'producer.json'), 'producer registry changed')
    require(sha(evidence / 'fixed.record') == producer['record_sha256'], 'original producer record changed')
    require((evidence / 'take.exit').read_text().strip() == '1', 'original producer verdict was relabelled')
    for name, expected in producer['work_files'].items():
        require(sha(evidence / name) == expected, 'producer evidence changed: ' + name)
    require_reuse_inputs(json.loads((evidence / 'fixed-inputs.json').read_text()), inputs(source), producer)
    require(sha(work / 'artifact/oracle-image.tar') == producer['artifact_sha256'], 'producer artifact changed')
    require((work / 'artifact.sha256').read_text().strip() == producer['artifact_sha256'], 'artifact digest declaration changed')
    subprocess.run([sys.executable, '-I', str(source / 'tools/vt/reference_environment.py')], cwd=source, check=True)
    return producer


def imported_pins():
    source, work, _, _, _, _ = ctx()
    check_inputs()
    require(not (work / 'artifact/oracle-image.tar').exists() and not (work / 'producer-evidence').exists(), 'import already attempted')
    prior_work = pathlib.Path(os.environ['COLD_PRODUCER_WORK']).resolve()
    prior_out = pathlib.Path(os.environ['COLD_PRODUCER_OUT']).resolve()
    require(prior_work != work and prior_out != pathlib.Path(os.environ['COLD_OUT']).resolve(), 'producer paths are not new take paths')
    producer = json.loads((rig() / 'producer.json').read_text())
    require_reuse_inputs(json.loads((prior_work / 'fixed-inputs.json').read_text()), inputs(source), producer)
    require(sha(prior_out / 'fixed.record') == producer['record_sha256'] and
            (prior_out / 'take.exit').read_text().strip() == '1', 'wrong original producer record or verdict')
    for name, expected in producer['work_files'].items():
        require(sha(prior_work / name) == expected, 'original producer evidence drift: ' + name)
    artifact = prior_work / 'artifact/oracle-image.tar'
    require(sha(artifact) == producer['artifact_sha256'], 'original artifact drift')
    evidence = work / 'producer-evidence'
    evidence.mkdir()
    for name in producer['work_files']:
        shutil.copyfile(prior_work / name, evidence / name)
    for name in ('fixed.record', 'take.exit'):
        shutil.copyfile(prior_out / name, evidence / name)
    (work / 'artifact').mkdir(exist_ok=True)
    shutil.copyfile(artifact, work / 'artifact/oracle-image.tar')
    shutil.copyfile(rig() / 'producer.json', work / 'producer-origin.json')
    (work / 'artifact.sha256').write_text(producer['artifact_sha256'] + '\n')
    (work / 'image-tag').write_text(inputs(source)['tag'] + '\n')
    verify_producer(source, work)
    print('PRODUCER completed-cold-head=%s original-record-exit=1 unchanged no-new-build' % producer['head'], flush=True)
    return inspect('imported-pins', work, work)


def normalize_run(args):
    """Permit source helpers' explicit offline flags, but never weaken them."""
    result = []
    i = 0
    while i < len(args):
        word = args[i]
        if word in ('--network', '--pull'):
            require(i + 1 < len(args), 'missing offline option value')
            value = args[i + 1]
            require(value == ('none' if word == '--network' else 'never'), 'non-offline container option')
            i += 2
        elif word.startswith('--network=') or word.startswith('--pull='):
            option, value = word.split('=', 1)
            require(value == ('none' if option == '--network' else 'never'), 'non-offline container option')
            i += 1
        else:
            result.append(word)
            i += 1
    return result


def engine(args):
    _, work, _, real, _, network = ctx()
    phase = os.environ.get('COLD_PHASE', 'dry')
    if args and args[0] == 'run':
        require(phase in ('pins', 'gate'), 'container run outside offline inspection/gate')
        args = ['run'] + normalize_run(args[1:])
    argv = common().engine_argv(real, work, args, 'pins' if phase == 'gate' else phase, network)
    with (work / 'engine-calls.jsonl').open('a') as out:
        out.write(json.dumps(dict(phase=phase, argv=argv)) + '\n')
    child = subprocess.Popen(argv)
    with (work / 'engine-pids.jsonl').open('a') as out:
        out.write(json.dumps(dict(pid=child.pid, phase=phase, operation=args[0])) + '\n')
    limit = 6000 if args[0] == 'build' and '--help' not in args else 6600 if args[0] == 'run' and phase == 'gate' else 60
    try:
        return child.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        (work / 'deadline.json').write_text(json.dumps(dict(pid=child.pid, phase=phase, seconds=limit)))
        print('INFRA oracle-fixed recorded child deadline pid=%d' % child.pid, flush=True)
        child.send_signal(signal.SIGTERM)
        try:
            child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            child.send_signal(signal.SIGKILL)
            child.wait(timeout=30)
        return 75


def dry():
    common().dry()
    source, work, here, _, _, _ = ctx()
    current = inputs(source)
    path = work / 'fixed-inputs.json'
    if path.exists():
        require(json.loads(path.read_text()) == current, 'fixed build input drift')
    else:
        path.write_text(json.dumps(current, indent=2))
    check = subprocess.run([sys.executable, '-I', str(source / 'ci/build-network.py'), '--recipe',
                            str(source / 'ci/oracle.Containerfile')], cwd=source, check=False)
    require(check.returncode == 0, 'the fixed recipe permits live acquisition')
    # The offline builder passes no per-RUN host overrides, so the engine's build is only asked to answer.
    help_result = subprocess.run([str(here / 'engine.sh'), 'build', '--help'],
                                 env=common().env_for(work, here, 'dry'), capture_output=True, text=True, timeout=70)
    require(help_result.returncode == 0, 'the engine does not answer build --help')
    print('DRY oracle-fixed ok', flush=True)


def check_inputs():
    source, work, _, _, _, _ = ctx()
    common().check_source(source)
    require(json.loads((work / 'fixed-inputs.json').read_text()) == inputs(source), 'fixed input identity changed')
    print('PASS oracle-fixed-inputs exact-head bytes-and-modes', flush=True)


def build():
    source, work, here, _, _, _ = ctx()
    check_inputs()
    require(not (work / 'build.status').exists() and not (work / 'artifact/oracle-image.tar').exists(), 'build already attempted')
    tag = inputs(source)['tag']
    (work / 'image-tag').write_text(tag + '\n')
    code = common().capture([sys.executable, '-I', str(source / 'ci/oracle-image'), '--tag', tag,
                              '--cache', str(work / 'artifact')], source,
                             common().env_for(work, here, 'build'), work / 'build.log')
    if (work / 'deadline.json').exists() or code == 75:
        (work / 'build.status').write_text('75\n')
        return 75
    (work / 'build.status').write_text(str(code) + '\n')
    require(code == 0, 'image build did not complete')
    artifact = work / 'artifact/oracle-image.tar'
    require(artifact.is_file(), 'new image artifact missing')
    (work / 'artifact.sha256').write_text(sha(artifact) + '\n')
    log = (work / 'build.log').read_text()
    policy = load_image(source).network_guard()
    for line in log.splitlines():
        policy.check_line(line)
    record = fetch_record(source, log)
    (work / 'acquisition.json').write_text(json.dumps(record, indent=2))
    print('PASS oracle-fixed-cold-build locked-inputs files=%d bytes=%d no-cache-input' % (record['files'], record['bytes']),
          flush=True)
    return 0


def fetch_record(source, log):
    """The fetcher's record of the files an offline build installed, held to `ci/oracle-inputs.lock`: one `SET oracle`
    line counting every locked file and byte, then `FETCH OK`; every locked file once in `ci/inputs/sources.txt`; and
    each file's bytes the lock's size and digest. Any source may have given a file, since its bytes are the lock's."""
    lines = log.splitlines()
    sets = [i for i, line in enumerate(lines)
            if re.fullmatch(r'SET oracle files=\d+ bytes=\d+ cache=\d+ librarian=\d+ snapshot=\d+ archive=\d+', line)]
    require(len(sets) == 1, 'the build log has no single SET line from the fetcher')
    require(sets[0] + 1 < len(lines) and lines[sets[0] + 1] == 'FETCH OK', 'the fetcher did not end FETCH OK')
    counted = re.fullmatch(r'SET oracle files=(\d+) bytes=(\d+) cache=(\d+) librarian=(\d+) snapshot=(\d+) archive=(\d+)',
                           lines[sets[0]])
    locked = []
    for line in (source / 'ci/oracle-inputs.lock').read_text().splitlines():
        fields = line.split()
        if len(fields) == 5 and fields[0] == 'oracle':
            kind, _, hexd = fields[4].partition(':')
            locked.append(dict(file=fields[1].rsplit('/', 1)[1], size=int(fields[3]), algo=kind.lower(), hex=hexd.lower()))
    require(locked, 'the lock names no oracle files')
    sources = {}
    for line in (source / 'ci/inputs/sources.txt').read_text().splitlines():
        fields = line.split()
        require(len(fields) == 4 and fields[0] not in sources, 'a malformed or repeated sources.txt line')
        sources[fields[0]] = dict(size=int(fields[1]), sha256=fields[2], url=fields[3])
    require(sorted(sources) == sorted(row['file'] for row in locked), 'sources.txt does not name every locked file once')
    for row in locked:
        data = (source / 'ci/inputs/debs' / row['file']).read_bytes()
        require(len(data) == row['size'] and hashlib.new(row['algo'], data).hexdigest() == row['hex'],
                row['file'] + ': its bytes are not the lock\'s')
        require(sources[row['file']]['size'] == len(data) and sources[row['file']]['sha256'] == hashlib.sha256(data).hexdigest(),
                row['file'] + ': sources.txt does not record its bytes')
    total = sum(row['size'] for row in locked)
    require(int(counted[1]) == len(locked) and int(counted[2]) == total, 'the SET line does not count the lock')
    hosts = {}
    for item in sources.values():
        host = item['url'].split('/')[2] if '://' in item['url'] else item['url']
        hosts[host] = hosts.get(host, 0) + 1
    return dict(files=len(locked), bytes=total, by_cache=int(counted[3]), by_librarian=int(counted[4]),
                by_snapshot=int(counted[5]), by_archive=int(counted[6]), hosts=hosts)


def inspect(phase, engine_work, primary):
    source, _, here, _, _, _ = ctx()
    artifact = primary / 'artifact/oracle-image.tar'
    require(sha(artifact) == (primary / 'artifact.sha256').read_text().strip(), 'image artifact changed')
    env = common().env_for(engine_work, here, 'pins')
    env['WARREN_IMAGE_CACHE'] = str(primary / 'artifact')
    code = common().capture(['bash', str(source / 'tools/in-container')], source, env, primary / (phase + '.log'))
    require(not (engine_work / 'deadline.json').exists(), 'deadline during pin inspection')
    packages = source / 'target/oracle/oracle-packages.txt'
    binaries = source / 'target/oracle/oracle-binaries.txt'
    require(packages.is_file() and binaries.is_file(), 'inspection did not read both inventories')
    delta = common().package_delta((source / 'ci/packages.txt').read_text(), packages.read_text())
    binary_match = binaries.read_bytes() == (source / 'ci/oracle-binaries.lock').read_bytes()
    observation = dict(status=code, packages=delta, binaries_match=binary_match,
                       image_id=(source / 'target/oracle/image-id.txt').read_text().strip(),
                       package_sha256=sha(packages), binary_sha256=sha(binaries))
    (primary / (phase + '.json')).write_text(json.dumps(observation, indent=2))
    if code == 0 and not delta and binary_match:
        print('PASS oracle-fixed-%s exact-package-and-binary-pins' % phase, flush=True)
        return 0
    if code == 1 and (delta or not binary_match):
        print('FAIL oracle-fixed-%s measured-pin-mismatch %s' % (phase, json.dumps(observation, sort_keys=True)), flush=True)
        return 1
    raise ValueError('inspection failed without a measured pin comparison')


def cold_pins():
    _, work, _, _, _, _ = ctx()
    require((work / 'build.status').read_text().strip() == '0', 'cold build not successful')
    return inspect('cold-pins', work, work)


@contextlib.contextmanager
def work_at(path):
    old = os.environ['COLD_WORK']
    os.environ['COLD_WORK'] = str(path)
    try:
        yield
    finally:
        os.environ['COLD_WORK'] = old


def restored_pins():
    _, primary, _, _, _, _ = ctx()
    restored = primary / 'restored'
    require(not restored.exists(), 'restored store already exists')
    with work_at(restored):
        common().dry()
        return inspect('restored-pins', restored, primary)


def verify_cold():
    source, work, _, _, _, _ = ctx()
    check_inputs()
    cold = json.loads((work / (primary_pin_name(work) + '.json')).read_text())
    restored = json.loads((work / 'restored-pins.json').read_text())
    for value in (cold, restored):
        require(value['status'] == 0 and not value['packages'] and value['binaries_match'], 'pin result is not exact green')
    require(cold['image_id'] == restored['image_id'], 'restored image differs from cold image')
    require(sha(work / 'artifact/oracle-image.tar') == (work / 'artifact.sha256').read_text().strip(), 'artifact drift')
    require(not (work / 'deadline.json').exists() and not (work / 'restored/deadline.json').exists(), 'deadline is not green')
    original = [json.loads(line) for line in (work / 'engine-calls.jsonl').read_text().splitlines()]
    reloads = [json.loads(line) for line in (work / 'restored/engine-calls.jsonl').read_text().splitlines()]
    builds = [row for row in original if 'build' in row['argv'] and '--help' not in row['argv']]
    imported = primary_pin_name(work) == 'imported-pins'
    if imported:
        producer = verify_producer(source, work)
        require(not builds and any('load' in row['argv'] for row in original), 'import must load without any new build')
        require(cold['image_id'] == producer['image_id'], 'imported image is not the bound producer image')
        producer_calls = [json.loads(line) for line in (work / 'producer-evidence/engine-calls.jsonl').read_text().splitlines()]
        builds = [row for row in producer_calls if 'build' in row['argv'] and '--help' not in row['argv']]
    require(len(builds) == 1 and '--no-cache' in builds[0]['argv'] and '--pull=always' in builds[0]['argv'], 'not one fresh producer build')
    for host in ('archive.ubuntu.com', 'security.ubuntu.com'):
        for address in ('127.0.0.1', '::1'):
            require(host + ':' + address in builds[0]['argv'], 'missing live-host override')
    require(not any('build' in row['argv'] and '--help' not in row['argv'] for row in reloads), 'restore rebuilt an image')
    require(any('load' in row['argv'] for row in reloads), 'restore did not load the new artifact')
    for row in original + reloads:
        if 'run' in row['argv']:
            require('--network=none' in row['argv'] and '--pull=never' in row['argv'], 'non-offline inspection')
    out = pathlib.Path(os.environ['COLD_OUT'])
    label = 'qualified' if imported else 'cold'
    (out / (label + '-engine-calls.jsonl')).write_text((work / 'engine-calls.jsonl').read_text())
    if imported:
        print('ORACLE-FIXED artifact-qualified=PASS exact-pins same-image offline-loads=2 no-new-cold-build original-verdict-preserved', flush=True)
    else:
        print('ORACLE-FIXED cold-and-restored=PASS exact-pins same-image offline-restore', flush=True)


def ready():
    source, work, here, _, _, _ = ctx()
    check_inputs()
    previous = pathlib.Path(os.environ['COLD_COLD_OUT'])
    require((previous / 'take.exit').read_text().strip() == '0', 'cold/restored take did not finish green')
    verified = subprocess.run(['bash', os.environ['COLD_RECORDER'], '--verify', '--heavy',
                               str(previous / 'fixed.record'), str(source), os.environ['COLD_SOURCE_HEAD'], 'warren'],
                              cwd=source, check=False)
    require(verified.returncode == 0, 'the preceding cold/restored record is not independently verified')
    if primary_pin_name(work) == 'imported-pins':
        producer = verify_producer(source, work)
        for name in ('imported-pins', 'restored-pins'):
            value = json.loads((work / (name + '.json')).read_text())
            require(value['image_id'] == producer['image_id'], 'qualified image identity drift')
    require(shutil.disk_usage(work).free >= 40 * 2 ** 30, 'less than 40 GiB free before the Linux take')
    available = int(re.search(r'^MemAvailable:\s+(\d+)', pathlib.Path('/proc/meminfo').read_text(), re.M).group(1)) * 1024
    require(available >= 16 * 2 ** 30, 'less than 16 GiB MemAvailable')
    wanted = set()
    for part in os.environ['COLD_CPUS'].split(','):
        ends = part.split('-')
        wanted.update(range(int(ends[0]), int(ends[-1]) + 1))
    require(set(os.sched_getaffinity(0)) == wanted, 'wrong Linux take affinity')
    info = common().proxy_json(work, here, 'info', '--format=json')
    store = {key.lower(): value for key, value in info['store'].items()}
    require(pathlib.Path(store['graphroot']).resolve() == work / 'store' and
            pathlib.Path(store['runroot']).resolve() == work / 'runroot', 'wrong Linux image store')
    cold = json.loads((work / (primary_pin_name(work) + '.json')).read_text())
    restored = json.loads((work / 'restored-pins.json').read_text())
    require(all(value['status'] == 0 and not value['packages'] and value['binaries_match'] for value in (cold, restored)),
            'cold/restored pins are not green')
    require(sha(work / 'artifact/oracle-image.tar') == (work / 'artifact.sha256').read_text().strip(), 'artifact drift')
    require((source / '.wolf-bin/STAMP').is_file(), 'Linux toolchain has not been staged')
    require(not (work / 'deadline.json').exists(), 'a prior engine deadline is unresolved')
    print('DRY oracle-linux ok exact-head cold-artifact toolchain-staged', flush=True)


def check_gate_log(text, mode='linux'):
    ends = []
    active = None
    for line in text.splitlines():
        if line.startswith('START '):
            require(active is None and re.fullmatch(r'START \S+', line) is not None, 'nested/malformed inner START')
            active = line[6:]
        if line.startswith('END '):
            found = re.fullmatch(r'END (\S+) exit=(\d+) secs=\d+(?:\.\d+)?', line)
            require(found is not None and active == found[1], 'malformed/unmatched inner END')
            ends.append((found[1], int(found[2])))
            active = None
        require(not line.startswith(('FAIL ', 'SKIP ')), 'red or skipped inner gate row: ' + line)
    require(active is None, 'unfinished inner gate step')
    require(ends and all(code == 0 for _, code in ends), 'nonzero inner gate END')
    require(len({name for name, _ in ends}) == len(ends), 'duplicate inner gate step')
    required_leaves = ['oracle-inputs-rows', 'reference-environment', 'reference-environment-rows', 'toolchain', 'oracle-bootstrap-rows', 'oracle-witness-rows', 'oracle-fixed-rig-rows', 'client-rows']
    if mode == 'linux':
        required_leaves += ['oracle-image', 'container-limits', 'fresh-fuzz-native']
    require(mode in ('linux', 'macos'), 'unknown gate mode')
    for required in required_leaves:
        require((required, 0) in ends, 'missing inner gate leaf: ' + required)
    last = 'fresh-fuzz-wide-break' if mode == 'linux' else 'client-rows'
    require(ends[-1] == (last, 0), 'gate did not reach its last leaf')
    for row in ('oracle-snapshot-package-pin', 'oracle-no-live-archive', 'oracle-inputs-cache-key', 'oracle-image-pin-mismatch'):
        require(any(line.strip() == 'PASS ' + row for line in text.splitlines()), 'missing executed row: ' + row)
    return ends


def gate():
    source, work, here, _, _, _ = ctx()
    ready()
    env = common().env_for(work, here, 'gate')
    env.pop('WARREN_PREPARE_ONLY', None)
    env['WARREN_FUZZ_PROFILE'] = 'pull-request'
    out = pathlib.Path(os.environ['COLD_OUT'])
    status = common().capture(['bash', str(source / 'tools/in-container')], source, env, out / 'linux-gate.log')
    if (work / 'deadline.json').exists():
        return 75
    if status == 0:
        ends = check_gate_log((out / 'linux-gate.log').read_text())
        print('PASS oracle-linux-inner-verdicts every-END=0 last=fresh-fuzz-wide-break leaves=%d' % len(ends), flush=True)
    print('ORACLE-LINUX gate-exit=%d' % status, flush=True)
    return status


def native():
    source = pathlib.Path(os.environ['NATIVE_SOURCE']).resolve()
    out = pathlib.Path(os.environ['NATIVE_OUT']).resolve()
    head = os.environ['NATIVE_HEAD']
    actual = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    require(actual == head, 'wrong native snapshot head')
    env = dict(os.environ, SHELL='/bin/sh', ENV='', BASH_ENV='', CARGO_BUILD_JOBS='2')
    code = common().capture(['bash', str(source / 'tools/gate'), 'macos'], source, env, out / 'native-gate.log')
    if code == 0:
        ends = check_gate_log((out / 'native-gate.log').read_text(), 'macos')
        print('PASS oracle-native-inner-verdicts every-END=0 last=client-rows leaves=%d' % len(ends), flush=True)
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('dry', 'inputs', 'build', 'cold-pins', 'imported-pins', 'restored-pins', 'verify-cold', 'ready', 'gate', 'native', 'engine'))
    parser.add_argument('arguments', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.mode == 'native':
            return native()
        if args.mode == 'engine':
            return engine(args.arguments)
        return {'dry': dry, 'inputs': check_inputs, 'build': build, 'cold-pins': cold_pins, 'imported-pins': imported_pins,
                'restored-pins': restored_pins, 'verify-cold': verify_cold, 'ready': ready, 'gate': gate}[args.mode]() or 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('INFRA oracle-fixed-%s %s' % (args.mode, error), flush=True)
        return 75


if __name__ == '__main__':
    raise SystemExit(main())
