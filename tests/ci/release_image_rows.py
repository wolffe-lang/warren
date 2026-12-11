#!/usr/bin/env python3
"""release-image-rows: the release-builder image's inventory, held to its own pins (ci/release-image).

The release tier's compiler lives in an image of its own, apart from the oracle image, which holds reference binaries
only. These rows hold that image's recipe and inventory:
- warren-release.toml names the oracle image's own base digest and snapshot, and asks for clang-17 and lld-17 at
  Ubuntu 24.04's 1:17.0.6-9ubuntu1.
- ci/release-packages.txt is the image's whole package list. warren-release.toml pins its SHA-256.
- ci/release-inputs.lock names every .deb by size and SHA512, one line a package, at the snapshot, each at the
  version the package list pins.
The live tree must pass, and each plant on a copy of it must be refused by name:
- an extra package line;
- a changed version;
- a missing line;
- a lock line at another version;
- an asked package absent;
- another base or snapshot than the oracle image's.
Every case prints one PASS or FAIL line; the row ends with its own and exits 1 on any miss.

  tests/ci/release_image_rows.py
"""
import hashlib
import importlib.machinery
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FILES = ('warren-release.toml', 'warren-oracle.toml', 'ci/release-packages.txt', 'ci/release-inputs.lock')


def load():
    path = ROOT / 'ci' / 'release-image'
    if not path.is_file():
        return None
    loader = importlib.machinery.SourceFileLoader('release_image', str(path))
    spec = importlib.util.spec_from_loader('release_image', loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def copy_tree(dest):
    for name in FILES:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    return dest


def repin(root):
    """Re-pin the copy's inventory digest, so a plant reaches the rule after the digest."""
    manifest = root / 'warren-release.toml'
    packages = (root / 'ci/release-packages.txt').read_bytes()
    lines = manifest.read_text().splitlines(keepends=True)
    manifest.write_text(''.join('packages_sha256 = "%s"\n' % hashlib.sha256(packages).hexdigest()
                                if line.startswith('packages_sha256 =') else line for line in lines))


def workflow_cases(case):
    """The CI workflow builds the release image in the image job, inside a step budget that outlasts the fetch's own,
    caches it by its recipe, and builds the release tier before the Linux gate, from that cache."""
    import re
    text = (ROOT / '.github/workflows/ci.yml').read_text()
    lines = text.splitlines()

    def block(name):
        start = lines.index('  %s:' % name)
        end = next((i for i in range(start + 1, len(lines)) if re.match(r'^  [a-z-]+:$', lines[i])), len(lines))
        return lines[start:end]

    def step_minutes(job, marker):
        at = next((i for i, l in enumerate(job) if marker in l), None)
        if at is None:
            return None
        start = max(i for i in range(at) if job[i].startswith('      - '))
        found = [l for l in job[start:at + 1] if l.strip().startswith('timeout-minutes:')]
        return int(found[0].split(':', 1)[1]) if found else None

    image, linux = block('image'), block('linux')
    oracle = step_minutes(image, 'python3 -I ci/oracle-image --tag')
    release = step_minutes(image, 'python3 -I ci/release-image --tag')
    head = [l for l in image[:image.index('    steps:')] if l.strip().startswith('timeout-minutes:')]
    job = int(head[0].split(':', 1)[1]) if head else None
    ok = release is not None and release * 60 >= 1800 + 750 and job is not None and oracle is not None \
        and job >= oracle + release + 10 and job <= 360
    case('workflow-release-image-step', ok, 'image job %s min, oracle step %s, release step %s (each >= the 1800 s fetch '
         'budget and 750 s of build; the job >= both + 10)' % (job, oracle, release))
    image_text, linux_text = '\n'.join(image), '\n'.join(linux)
    key = 'key: warren-release-image-${{ steps.release-key.outputs.tag }}'
    ok = key in image_text and key in linux_text and 'fail-on-cache-miss: true' in linux_text \
        and 'tag=$(python3 -I ci/release-image --print-tag)' in image_text
    case('workflow-release-image-cached', ok, 'the image job saves and the linux job restores the image by its recipe')
    gate = linux_text[linux_text.index('      - id: gate'):]
    ok = 'bash tools/release-build' in gate and gate.index('bash tools/release-build') < gate.index('bash tools/in-container') \
        and 'WARREN_RELEASE_IMAGE_CACHE: ${{ runner.temp }}/release-image' in gate
    case('workflow-release-before-gate', ok, 'tools/release-build runs in the gate step, before tools/in-container')
    ok = 'release-fetch: ${{ steps.release.outputs.fetch }}' in image_text
    case('workflow-release-fetch-output', ok, 'the image job names a release-image fetch failure as its own output')
    import json
    import os
    import subprocess

    def verdict(image):
        needs = {'plan': {'result': 'success', 'outputs': {'tier': 'pr', 'jobs': '["plan-test", "linux"]'}},
                 'plan-test': {'result': 'success'}, 'image': image, 'linux': {'result': 'skipped'},
                 'macos': {'result': 'skipped'}}
        env = {k: v for k, v in os.environ.items() if not k.startswith('GITHUB_')}
        env['NEEDS'] = json.dumps(needs)
        return subprocess.run([sys.executable, '-I', str(ROOT / 'ci/tiers.py'), 'verdict'], env=env,
                              capture_output=True, text=True)
    p = verdict({'result': 'failure', 'outputs': {'fetch': '', 'release-fetch': 'failure'}})
    said = p.stdout + p.stderr
    case('verdict-release-fetch-failure', p.returncode == 75 and 'FETCH-FAILURE release image' in said
         and 'not a gate verdict' in said, 'exit %d: %s' % (p.returncode, ' '.join(said.split())[:160]))


def main():
    results = []

    def case(name, ok, detail):
        results.append((name, ok))
        print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail), flush=True)

    module = load()
    if module is None or not all((ROOT / name).is_file() for name in FILES):
        missing = [name for name in ('ci/release-image',) + FILES if not (ROOT / name).is_file()]
        case('release-inventory-present', False, 'missing: %s' % ' '.join(missing))
        print('FAIL release-image-rows: 1 of 1 cases: release-inventory-present', flush=True)
        return 1

    try:
        got = module.validate(ROOT)
        case('live-tree', True, 'packages=%d lock=%d clang-17=%s lld-17=%s' % (
            got['packages'], got['lock'], got['clang-17'], got['lld-17']))
    except ValueError as error:
        case('live-tree', False, str(error))

    def refused(name, mutate, want, repinned=True):
        with tempfile.TemporaryDirectory(prefix='release-image-rows-') as temp:
            root = copy_tree(Path(temp))
            mutate(root)
            if repinned:
                repin(root)
            try:
                module.validate(root)
                case(name, False, 'not refused')
            except ValueError as error:
                case(name, want in str(error), 'refused: %s' % error)

    def edit(root, name, old, new):
        path = root / name
        text = path.read_text()
        if old not in text:
            raise AssertionError('the plant found no %r in %s' % (old, name))
        path.write_text(text.replace(old, new, 1))

    def extra(root):
        path = root / 'ci/release-packages.txt'
        path.write_text(path.read_text() + 'extra=1\n')

    def changed(root):
        edit(root, 'ci/release-packages.txt', 'clang-17=1:17.0.6-9ubuntu1\n', 'clang-17=1:17.0.6-9ubuntu2\n')

    def missing(root):
        # A locked package that is not asked for, so the rule after the digest is the lock's.
        locked = [l.split()[2].split('_')[0] for l in (root / 'ci/release-inputs.lock').read_text().splitlines()
                  if l.strip() and not l.startswith('#')]
        gone = next(name for name in locked if name not in ('clang-17', 'lld-17'))
        path = root / 'ci/release-packages.txt'
        lines = path.read_text().splitlines(keepends=True)
        path.write_text(''.join(l for l in lines if not l.startswith(gone + '=')))

    def lock_version(root):
        edit(root, 'ci/release-inputs.lock', 'lld-17_1%3a17.0.6-9ubuntu1_amd64.deb', 'lld-17_1%3a17.0.6-9ubuntu2_amd64.deb')

    def asked(root):
        edit(root, 'warren-release.toml', '"clang-17", "lld-17"', '"clang-17", "lld-17", "clang-tools-17"')

    def base(root):
        edit(root, 'warren-release.toml', 'snapshot = "20261101T000000Z"', 'snapshot = "20261106T000000Z"')

    refused('extra-line', extra, 'release-inventory-digest', repinned=False)
    refused('changed-version', changed, 'release-inventory-digest', repinned=False)
    refused('missing-line', missing, 'release-inventory-digest', repinned=False)
    refused('changed-version-repinned', changed, 'release-asked-version')
    refused('missing-line-repinned', missing, 'release-lock-and-inventory-differ')
    refused('lock-other-version', lock_version, 'release-lock-and-inventory-differ')
    refused('asked-absent', asked, 'release-asked-version')
    refused('other-snapshot', base, 'release-base-or-snapshot')

    workflow_cases(case)

    failed = [name for name, ok in results if not ok]
    if failed:
        print('FAIL release-image-rows: %d of %d cases: %s' % (len(failed), len(results), ' '.join(failed)), flush=True)
        return 1
    print('PASS release-image-rows cases=%d' % len(results), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
