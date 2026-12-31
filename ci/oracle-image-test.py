#!/usr/bin/env python3
"""The oracle image comes from its recipe's cache when it can, and is built and
saved when it cannot: its inputs first (ci/oracle-inputs, every .deb by the
lock's digest), then the build, with no network. An inputs fetch that fails is
a fetch failure (status 75), never a gate verdict, through the tier's verdict
too, and no build starts; a build that fails is never called a fetch failure,
since it fetches nothing. The image step outlasts the inputs' fetch budget and
the build. Adapted from howl's (trunk 19060c2)."""
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]

FAKE = '''#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1" in
  load) [ "$FAKE_MODE" = badload ] && { echo 'open: invalid tar header' >&2; exit 1; }; exit 0 ;;
  image) [ "$FAKE_MODE" = absent ] && exit 1; exit 0 ;;
  save) shift; [ "$1" = -o ] && echo image > "$2"; exit 0 ;;
  build)
    case "$FAKE_MODE" in
      fetch) echo '#9 E: Failed to fetch https://snapshot.ubuntu.com/x.deb 503 Service Unavailable'
             echo '#9 FETCH-FAILURE package mirror: apt-get install failed 5 times (last status 124)' ; exit 1 ;;
      broken) echo '#4 ERROR: failed to solve: dockerfile parse error' ; exit 1 ;;
      *) echo '#10 DONE' ; exit 0 ;;
    esac ;;
esac
exit 2
'''


DEB = 'x_1.0-1_amd64.deb'
DEB_BYTES = b'a stand-in package\n'
# A source no row may reach: every fetch here is the cache or refused at once.
NOWHERE = 'http://127.0.0.1:9/'


class OracleImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        (self.dir / 'bin').mkdir()
        self.engine = self.dir / 'bin/engine'
        self.engine.write_text(FAKE)
        self.engine.chmod(0o755)
        self.cache = self.dir / 'cache'
        self.log = self.dir / 'calls'
        # A scratch checkout: the builder, the fetcher, the guard and the recipe as they are here, one
        # locked input already in place.
        self.root = self.dir / 'root'
        (self.root / 'ci/inputs/debs').mkdir(parents=True)
        for name in ('oracle-image', 'oracle-inputs', 'build-network.py', 'oracle.Containerfile'):
            if (ROOT / 'ci' / name).is_file():
                shutil.copy2(ROOT / 'ci' / name, self.root / 'ci' / name)
        (self.root / 'ci/oracle-inputs.lock').write_text('oracle %subuntu/20261101T000000Z/pool/main/x/x/%s %s %d SHA512:%s\n' % (
            NOWHERE, DEB, DEB, len(DEB_BYTES), hashlib.sha512(DEB_BYTES).hexdigest()))
        (self.root / 'ci/inputs/debs' / DEB).write_bytes(DEB_BYTES)

    def run_image(self, mode='ok', cache=True, extra=()):
        env = dict(PATH='/usr/bin:/bin', FAKE_LOG=str(self.log), FAKE_MODE=mode, WARREN_ENGINE=str(self.engine),
                   WARREN_CPUS='3', WARREN_MEMORY='5g', ORACLE_INPUTS_LIBRARIAN=NOWHERE,
                   ORACLE_INPUTS_ARCHIVE=NOWHERE, ORACLE_INPUTS_PAUSE='0', ORACLE_INPUTS_BUDGET='30', ORACLE_INPUTS_FILE_SECONDS='2')
        argv = ['python3', '-I', str(self.root / 'ci/oracle-image'), '--tag', 'wr00-oracle:test']
        argv += ['--cache', str(self.cache)] if cache else []
        p = subprocess.run(argv + list(extra), cwd=self.root, env=env, capture_output=True, text=True)
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return p, [line.split()[0] for line in lines], lines

    def test_cached_image_is_loaded_not_built(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('image')
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('load', calls)
        self.assertNotIn('build', calls)
        self.assertNotIn('FETCH OK', p.stdout, 'a restored image fetches nothing')

    def test_missing_cache_fetches_then_builds_offline_and_saves(self):
        p, calls, lines = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([c for c in calls if c in ('build', 'save')], ['build', 'save'])
        self.assertTrue((self.cache / 'oracle-image.tar').is_file())
        self.assertIn('FETCH OK', p.stdout, 'the inputs are fetched before the build')
        build = next(line for line in lines if line.startswith('build '))
        self.assertIn('--network=none', build, 'the build has no network')

    def test_without_a_cache_it_builds_and_saves_nothing(self):
        p, calls, _ = self.run_image(cache=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([c for c in calls if c in ('load', 'build', 'save')], ['build'])

    def test_inputs_fetch_failure_ends_before_a_build(self):
        (self.root / 'ci/inputs/debs' / DEB).unlink()
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 75, p.stdout + p.stderr)
        self.assertIn('FETCH-FAILURE oracle-inputs: ' + DEB, p.stdout)
        self.assertIn('FETCH-FAILURE oracle image', p.stdout)
        self.assertIn('::error title=Oracle input fetch failure::', p.stdout)
        self.assertIn('not a gate verdict', p.stdout)
        self.assertNotIn('build', calls, 'no build starts')
        self.assertNotIn('save', calls)
        self.assertFalse((self.cache / 'oracle-image.tar').exists())

    def test_a_build_is_never_called_a_fetch_failure(self):
        for mode in ('broken', 'fetch'):
            p, calls, _ = self.run_image(mode)
            self.assertEqual(p.returncode, 1, mode)
            self.assertIn('FAIL oracle-image', p.stdout, mode)
            self.assertNotIn('FETCH-FAILURE oracle image', p.stdout, mode)

    def test_unreadable_cache_falls_back_to_a_build(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('torn')
        p, calls, _ = self.run_image('badload')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([c for c in calls if c in ('load', 'build', 'save')], ['load', 'build', 'save'])

    def test_the_build_is_the_gates_own(self):
        p, _, lines = self.run_image(cache=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        build = next(line for line in lines if line.startswith('build '))
        for word in ('--network=none', '--memory 5g', '--memory-swap 5g', '--build-arg BUILD_CPUS=3',
                     '-f ci/oracle.Containerfile', '-t wr00-oracle:test'):
            self.assertIn(word, build)

    def test_the_recipe_and_the_build_output_are_still_guarded(self):
        recipe = self.root / 'ci/oracle.Containerfile'
        recipe.write_text(recipe.read_text() + "RUN apt-get update\n")
        recipe.write_text("RUN printf 'deb http://archive.ubuntu.com/ubuntu noble main' > /etc/apt/sources.list\n" + recipe.read_text())
        p, calls, _ = self.run_image(cache=False)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn('FAIL oracle-no-live-archive', p.stdout)
        self.assertNotIn('build', calls)

    def test_the_tag_is_keyed_by_the_recipe(self):
        p = subprocess.run(['python3', '-I', str(ROOT / 'ci/oracle-image'), '--print-tag'], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        h = hashlib.sha256()
        names = ('.dockerignore', 'ci/oracle.Containerfile', 'ci/oracle-inputs', 'ci/oracle-inputs.lock',
                 'ci/oracle-image', 'ci/build-network.py')
        for name in names:
            path = ROOT / name
            mode = '0755' if path.stat().st_mode & stat.S_IXUSR else '0644'
            h.update((name + '\0' + mode + '\0' + hashlib.sha256(path.read_bytes()).hexdigest() + '\n').encode())
        self.assertEqual(p.stdout.strip(), 'wr00-oracle:' + h.hexdigest()[:20])
        self.assertIn('python3 -I "$root/ci/oracle-image" --print-tag', (ROOT / 'tools/in-container').read_text())


class ImageTagModes(unittest.TestCase):
    RECIPE = ('.dockerignore', 'ci/oracle.Containerfile', 'ci/oracle-inputs', 'ci/oracle-inputs.lock',
              'ci/oracle-image', 'ci/build-network.py', 'ci/release.Containerfile',
              'ci/release-inputs.lock', 'ci/release-image')
    BUILDERS = ('oracle-image', 'release-image')

    def checkout(self, name, mask):
        root = self.dir / name
        (root / 'ci').mkdir(parents=True)
        previous = os.umask(mask)
        try:
            for item in self.RECIPE:
                source = ROOT / item
                executable = bool(source.stat().st_mode & stat.S_IXUSR)
                mode = 0o777 if executable else 0o666
                fd = os.open(root / item, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
                with os.fdopen(fd, 'wb') as target:
                    target.write(source.read_bytes())
                self.assertEqual(stat.S_IMODE((root / item).stat().st_mode), mode & ~mask)
        finally:
            os.umask(previous)
        return root

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = pathlib.Path(temp.name)

    def printed(self, root, builder):
        return subprocess.run([sys.executable, '-I', str(root / 'ci' / builder), '--print-tag'], cwd=root,
                              capture_output=True, text=True, timeout=10)

    def tag(self, root, builder):
        p = self.printed(root, builder)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout.strip(), r'^wr00-(oracle|release):[a-f0-9]{20}$')
        return p.stdout.strip()

    def test_tags_ignore_checkout_umask(self):
        canonical = self.checkout('umask-022', 0o022)
        group_write = self.checkout('umask-002', 0o002)
        for builder in self.BUILDERS:
            with self.subTest(builder=builder):
                self.assertEqual(self.tag(canonical, builder), self.tag(group_write, builder))

    def test_tags_bind_content_and_executable_state_and_refuse_links(self):
        root = self.checkout('controls', 0o022)
        for builder in self.BUILDERS:
            with self.subTest(builder=builder):
                recipe = root / 'ci/oracle-inputs'
                original = self.tag(root, builder)
                data = recipe.read_bytes()
                mode = stat.S_IMODE(recipe.stat().st_mode)
                recipe.write_bytes(data + b'\n')
                self.assertNotEqual(self.tag(root, builder), original)
                recipe.write_bytes(data)
                recipe.chmod(mode ^ 0o111)
                self.assertNotEqual(self.tag(root, builder), original)
                recipe.chmod(mode)
                self.assertEqual(self.tag(root, builder), original)
                other = recipe.with_name('ordinary-input')
                recipe.rename(other)
                recipe.symlink_to(other.name)
                try:
                    refused = self.printed(root, builder)
                    self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
                    self.assertIn('a build input is a symbolic link: ci/oracle-inputs', refused.stdout + refused.stderr)
                finally:
                    recipe.unlink()
                    other.rename(recipe)


# The inputs' whole-set bound (ci/oracle-inputs --budget, and ORACLE_INPUTS_BUDGET's default).
FETCH_BUDGET = 1800
# Time the image step needs beyond the fetch: the base image, the local install,
# the layer export and the image save.
BUILD_ALLOWANCE = 750
# Time the image job needs beyond the image step: the checkout and the cache
# restores and saves.
REST_ALLOWANCE_MINUTES = 10
# A hosted job may run at most six hours.
HOSTED_JOB_MINUTES = 360


def workflow():
    return (ROOT / '.github/workflows/ci.yml').read_text().splitlines()


def job_block(lines, name):
    start = lines.index('  %s:' % name)
    end = next((i for i in range(start + 1, len(lines)) if re.match(r'^  [a-z-]+:$', lines[i])), len(lines))
    return lines[start:end]


def minutes(lines):
    for line in lines:
        if line.strip().startswith('timeout-minutes:'):
            return int(line.split(':', 1)[1])
    return None


class FetchBudget(unittest.TestCase):
    def test_step_budget_covers_the_fetch(self):
        fetcher = (ROOT / 'ci/oracle-inputs').read_text()
        self.assertIn("os.environ.get('ORACLE_INPUTS_BUDGET', '%d')" % FETCH_BUDGET, fetcher,
                      'the fetch budget is the one counted here')
        lines = workflow()
        image = job_block(lines, 'image')
        run = next(i for i, l in enumerate(image) if 'python3 -I ci/oracle-image --tag' in l)
        start = max(i for i in range(run) if image[i].startswith('      - '))
        step = minutes(image[start:run + 1])
        self.assertIsNotNone(step, 'the image step has its own timeout-minutes')
        self.assertGreaterEqual(step * 60, FETCH_BUDGET + BUILD_ALLOWANCE,
                                'the image step outlasts the fetch budget, so a fetch ends by its own failure')
        job = minutes(image[:image.index('    steps:')])
        self.assertGreaterEqual(job, step + REST_ALLOWANCE_MINUTES)
        self.assertLessEqual(job, HOSTED_JOB_MINUTES)

    def test_the_cache_is_keyed_by_the_recipe(self):
        lines = workflow()
        key = "key: warren-oracle-image-${{ steps.oracle-key.outputs.tag }}"
        image = '\n'.join(job_block(lines, 'image'))
        self.assertIn('uses: actions/cache/restore@v4', image)
        self.assertLess(image.index('id: oracle-key'), image.index('id: image-cache'))
        self.assertIn('tag=$(python3 -I ci/oracle-image --print-tag)', image)
        self.assertIn(key, image)
        restore, build, save = (image.index('id: image-cache'), image.index('python3 -I ci/oracle-image --tag'),
                                image.index('uses: actions/cache/save@v4'))
        self.assertLess(restore, build)
        self.assertLess(build, save)
        self.assertIn("if: ${{ steps.image-cache.outputs.cache-hit != 'true' }}", image[build:])
        self.assertIn('key: ${{ steps.image-cache.outputs.cache-primary-key }}', image[save:])
        self.assertIn('fetch: ${{ steps.image.outputs.fetch }}', image)
        linux = '\n'.join(job_block(lines, 'linux'))
        self.assertIn('needs: [plan, image]', linux)
        self.assertLess(linux.index('id: oracle-key'), linux.index('uses: actions/cache/restore@v4'))
        self.assertIn('tag=$(python3 -I ci/oracle-image --print-tag)', linux)
        self.assertIn(key, linux)
        self.assertIn('fail-on-cache-miss: true', linux)
        self.assertIn('WARREN_IMAGE_CACHE: ${{ runner.temp }}/oracle-image', linux)
        tier = '\n'.join(job_block(lines, 'tier'))
        self.assertIn('image', re.search(r'needs: \[([^]]*)\]', tier).group(1).split(', '))

    def verdict(self, image, linux):
        needs = {'plan': {'result': 'success', 'outputs': {'tier': 'pr', 'jobs': '["plan-test", "linux"]'}},
                 'plan-test': {'result': 'success'}, 'image': image, 'linux': linux, 'macos': {'result': 'skipped'}}
        env = {k: v for k, v in os.environ.items() if not k.startswith('GITHUB_')}
        env['NEEDS'] = json.dumps(needs)
        return subprocess.run([sys.executable, '-I', str(ROOT / 'ci/tiers.py'), 'verdict'], env=env,
                              capture_output=True, text=True)

    def test_the_verdict_names_a_fetch_failure(self):
        p = self.verdict({'result': 'failure', 'outputs': {'fetch': 'failure'}}, {'result': 'skipped'})
        self.assertEqual(p.returncode, 75, p.stdout + p.stderr)
        self.assertIn('FETCH-FAILURE oracle image', p.stdout + p.stderr)
        self.assertIn('not a gate verdict', p.stdout + p.stderr)
        red = self.verdict({'result': 'success', 'outputs': {}}, {'result': 'failure'})
        self.assertEqual(red.returncode, 1, red.stdout + red.stderr)
        self.assertNotIn('FETCH-FAILURE', red.stdout + red.stderr)
        self.assertIn('selected job did not succeed: linux', red.stderr)
        other = self.verdict({'result': 'failure', 'outputs': {}}, {'result': 'skipped'})
        self.assertEqual(other.returncode, 1, other.stdout + other.stderr)
        self.assertNotIn('FETCH-FAILURE', other.stdout + other.stderr)


if __name__ == '__main__':
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(OracleImage),
                                unittest.defaultTestLoader.loadTestsFromTestCase(ImageTagModes),
                                unittest.defaultTestLoader.loadTestsFromTestCase(FetchBudget)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(('PASS' if result.wasSuccessful() else 'FAIL') + ' oracle-image')
    raise SystemExit(not result.wasSuccessful())
