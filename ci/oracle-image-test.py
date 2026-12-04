#!/usr/bin/env python3
"""The oracle image comes from its recipe's cache when it can, is built and
saved when it cannot, and a package-mirror failure during the build is a
fetch failure (status 75), never a gate verdict, through the tier's verdict
too. Every network fetch in the recipe is bounded and retried, and the image
job's budget outlasts the whole ladder. Adapted from howl's (trunk 19060c2)."""
import json
import os
import pathlib
import re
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

    def run_image(self, mode='ok', cache=True, extra=()):
        env = dict(PATH='/usr/bin:/bin', FAKE_LOG=str(self.log), FAKE_MODE=mode, WARREN_ENGINE=str(self.engine),
                   WARREN_CPUS='3', WARREN_MEMORY='5g')
        argv = ['python3', '-I', str(ROOT / 'ci/oracle-image'), '--tag', 'wr00-oracle:test']
        argv += ['--cache', str(self.cache)] if cache else []
        p = subprocess.run(argv + list(extra), cwd=ROOT, env=env, capture_output=True, text=True)
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return p, [line.split()[0] for line in lines], lines

    def test_cached_image_is_loaded_not_built(self):
        self.cache.mkdir()
        (self.cache / 'oracle-image.tar').write_text('image')
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('load', calls)
        self.assertNotIn('build', calls)

    def test_missing_cache_builds_and_saves(self):
        p, calls, _ = self.run_image()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([c for c in calls if c in ('build', 'save')], ['build', 'save'])
        self.assertTrue((self.cache / 'oracle-image.tar').is_file())

    def test_without_a_cache_it_builds_and_saves_nothing(self):
        p, calls, _ = self.run_image(cache=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([c for c in calls if c in ('load', 'build', 'save')], ['build'])

    def test_mirror_failure_is_a_fetch_failure(self):
        p, calls, _ = self.run_image('fetch')
        self.assertEqual(p.returncode, 75)
        self.assertIn('FETCH-FAILURE oracle image', p.stdout)
        self.assertIn('::error title=Package mirror fetch failure::', p.stdout)
        self.assertIn('not a gate verdict', p.stdout)
        self.assertNotIn('save', calls)
        self.assertFalse((self.cache / 'oracle-image.tar').exists())

    def test_other_build_failure_is_not_called_a_fetch(self):
        p, calls, _ = self.run_image('broken')
        self.assertEqual(p.returncode, 1)
        self.assertIn('FAIL oracle-image', p.stdout)
        self.assertNotIn('FETCH-FAILURE oracle image', p.stdout)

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
        for word in ('--memory 5g', '--memory-swap 5g', '--build-arg BUILD_CPUS=3', '-f ci/oracle.Containerfile',
                     '-t wr00-oracle:test'):
            self.assertIn(word, build)

    def test_build_blocks_live_archive_in_every_run(self):
        p, _, lines = self.run_image(cache=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        build = next(line for line in lines if line.startswith('build '))
        for host in ('archive.ubuntu.com', 'security.ubuntu.com'):
            for address in ('127.0.0.1', '::1'):
                self.assertIn('--add-host %s:%s' % (host, address), build)

    def test_the_tag_is_keyed_by_the_recipe(self):
        p = subprocess.run(['python3', '-I', str(ROOT / 'ci/oracle-image'), '--print-tag'], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        import hashlib
        h = hashlib.sha256()
        names = ('.dockerignore', 'ci/oracle.Containerfile', 'ci/apt-retry', 'ci/oracle-image', 'ci/build-network.py')
        names += tuple(sorted(str(path.relative_to(ROOT)) for path in (ROOT / 'ci/bootstrap').rglob('*') if path.is_file()))
        for name in names:
            path = ROOT / name
            mode = format(stat.S_IMODE(path.stat().st_mode), '04o')
            h.update((name + '\0' + mode + '\0' + hashlib.sha256(path.read_bytes()).hexdigest() + '\n').encode())
        self.assertEqual(p.stdout.strip(), 'wr00-oracle:' + h.hexdigest()[:20])
        self.assertIn('python3 -I "$root/ci/oracle-image" --print-tag', (ROOT / 'tools/in-container').read_text())


# Time the image step needs beyond the fetch ladder: the base image, the local
# install from already fetched archives, the layer export and the cache save.
BUILD_ALLOWANCE = 750
# Time the image job needs beyond the image step: the checkout and the cache
# restore and save.
REST_ALLOWANCE_MINUTES = 10
# A hosted job may run at most six hours.
HOSTED_JOB_MINUTES = 360


def recipe():
    return (ROOT / 'ci/oracle.Containerfile').read_text()


def fetches(text):
    """Each network fetch in the recipe: (attempts, kill, limit), the limit None when unbounded."""
    found = []
    for m in re.finditer(r'apt-retry (\d+) (timeout --kill-after=(\d+) (\d+) )?\$apt (?:-o \S+ )*'
                         r'(update|install --download-only)', text):
        found.append((int(m.group(1)), int(m.group(3) or 0), int(m.group(4)) if m.group(4) else None))
    return found


def ladder_worst_case():
    """Seconds the recipe's fetch ladder can take before it gives up; None when a fetch is unbounded."""
    retry = (ROOT / 'ci/apt-retry').read_text()
    delay = int(re.search(r'delay=\$\{APT_RETRY_DELAY:-(\d+)\}', retry).group(1))
    total = 0
    for attempts, kill, limit in fetches(recipe()):
        if limit is None:
            return None
        total += attempts * (limit + kill) + delay * attempts * (attempts - 1) // 2
    return total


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
    def test_every_fetch_is_bounded(self):
        text = recipe()
        found = fetches(text)
        self.assertEqual(len(found), 2, 'snapshot index and package fetch, each through apt-retry')
        for attempts, kill, limit in found:
            self.assertIsNotNone(limit, 'every fetch attempt is bounded by timeout')
            self.assertGreater(kill, 0)
            self.assertGreaterEqual(attempts, 2)
        uses = re.findall(r'\$apt (?:-o \S+ )*([a-z-]+(?: --[a-z-]+)?)', text)
        offline = [u for u in uses if u == 'install --no-download']
        self.assertEqual(len(offline), 1, 'the package set is installed from its fetched archives only')
        self.assertEqual(len(uses), len(found) + len(offline), 'no other apt-get call reaches the network')
        self.assertNotIn('apt-get install', text.replace('apt="apt-get', ''))

    def test_step_budget_covers_the_ladder(self):
        total = ladder_worst_case()
        self.assertIsNotNone(total, 'an unbounded fetch has no worst case, so no step budget covers it')
        lines = workflow()
        image = job_block(lines, 'image')
        run = next(i for i, l in enumerate(image) if 'python3 -I ci/oracle-image --tag' in l)
        start = max(i for i in range(run) if image[i].startswith('      - '))
        step = minutes(image[start:run + 1])
        self.assertIsNotNone(step, 'the image step has its own timeout-minutes')
        self.assertGreaterEqual(step * 60, total + BUILD_ALLOWANCE,
                                'the image step outlasts the ladder, so the ladder ends by its fetch failure')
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
                                unittest.defaultTestLoader.loadTestsFromTestCase(FetchBudget)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(('PASS' if result.wasSuccessful() else 'FAIL') + ' oracle-image')
    raise SystemExit(not result.wasSuccessful())
