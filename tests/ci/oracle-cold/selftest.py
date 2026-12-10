#!/usr/bin/env python3
"""Local fixtures for the cold witness; no real engine or network is used."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('cold_witness', HERE / 'cold.py')
COLD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COLD)


class Witness(unittest.TestCase):
    def test_preflight_uses_configured_engine_not_path(self):
        manifest = (HERE / 'cold.manifest').read_text().splitlines()
        declared = []
        for line in manifest:
            if line.startswith('step '):
                for word in line.split():
                    if word.startswith('tools='):
                        declared.extend(word[6:].split(','))
        unavailable = sorted(set(declared) & {'podman', 'slirp4netns', 'pasta'})
        self.assertEqual(unavailable, [],
                         'the recorder must not require engine/helper names on PATH when the dry calls COLD_ENGINE_REAL')
        self.assertIn('check_source(source)', (HERE / 'cold.py').read_text())
        self.assertIn('proxy_json(work, rig,', (HERE / 'cold.py').read_text())

    def test_context_requires_ipv4_only_pasta(self):
        with tempfile.TemporaryDirectory(prefix='cold-pasta-') as temp:
            env, _, _, _ = self.fixture(pathlib.Path(temp))
            for network in ('pasta:--ipv4-only', 'pasta:--ipv4-only,--outbound-if4,test0'):
                env['COLD_BUILD_NETWORK'] = network
                with patch.dict(os.environ, env, clear=True):
                    try:
                        actual = COLD.context()
                    except ValueError as error:
                        self.fail('the configured IPv4-only pasta mode was refused: ' + str(error))
                    self.assertEqual(actual[-1], network)
            for network in ('host', 'slirp4netns:outbound_addr=test0', 'pasta', 'pasta:--map-gw',
                            'pasta:--outbound-if4,test0,--outbound-if6,test0',
                            'pasta:--ipv4-only,--outbound-if4,test0,--outbound-if6,test0'):
                env['COLD_BUILD_NETWORK'] = network
                with patch.dict(os.environ, env, clear=True), self.assertRaises(ValueError):
                    COLD.context()

    def test_inspection_uses_host_bash_not_an_absolute_path(self):
        with tempfile.TemporaryDirectory(prefix='cold-bash-') as temp:
            env, work, _, _ = self.fixture(pathlib.Path(temp))
            source = pathlib.Path(env['COLD_SOURCE'])
            (work / 'artifact').mkdir()
            (work / 'artifact/oracle-image.tar').write_text('fresh output fixture\n')
            (source / 'ci').mkdir()
            (source / 'target/oracle').mkdir(parents=True)
            for path, text in (('ci/packages.txt', 'a=1\n'), ('target/oracle/oracle-packages.txt', 'a=1\n'),
                               ('ci/oracle-binaries.lock', 'binary=fixture\n'),
                               ('target/oracle/oracle-binaries.txt', 'binary=fixture\n')):
                (source / path).write_text(text)
            with patch.dict(os.environ, env, clear=True), patch.object(COLD, 'capture', return_value=0) as run:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(COLD.pins(), 0)
                self.assertEqual(run.call_args.args[0][0], 'bash',
                                 'offline inspection must use host Bash, not assume /bin/bash exists')

    def test_source_and_observed_acquisition_are_separate(self):
        order = COLD.recipe_order('RUN sh /pins/apt-retry 5 timeout $apt update;\n'
                                  'sh /pins/apt-retry 5 timeout $apt install --download-only ca-certificates;\n'
                                  'sed -i rewrite\n')
        self.assertEqual(order['index_line'], 1)
        self.assertEqual(order['acquisition_line'], 2)
        self.assertEqual(order['switch_line'], 3)
        self.assertTrue(order['first_acquisition_before_switch'])
        self.assertEqual(COLD.first_uri('noise\nGet:1 http://archive.ubuntu.com/ubuntu noble InRelease\n'),
                         'http://archive.ubuntu.com/ubuntu')
        with self.assertRaises(ValueError):
            COLD.first_uri('RUN echo http://archive.ubuntu.com/ubuntu\n')
        fixed = COLD.recipe_order('RUN sed -i rewrite; sh /pins/apt-retry 5 timeout $apt install --download-only ca-certificates;\n')
        self.assertFalse(fixed['first_acquisition_before_switch'])
        index = 'Get:1 http://archive.ubuntu.com/ubuntu noble InRelease [256 kB]\n'
        package = 'Get:2 http://archive.ubuntu.com/ubuntu noble-updates/main amd64 ca-certificates all 20261130ubuntu0.24.04.1 [160 kB]\n'
        self.assertEqual(COLD.first_package(index + package),
                         dict(uri='http://archive.ubuntu.com/ubuntu', line=package.strip()))
        with self.assertRaises(ValueError):
            COLD.first_package(index)
        with self.assertRaises(ValueError):
            COLD.first_package('RUN echo ca-certificates 20261130ubuntu0.24.04.1\n')

    def test_source_names_the_offline_recipe_inputs(self):
        # A tree with the locked-inputs recipe holds its fetcher and lock by digest, not ci/apt-retry, which it no
        # longer has; a tree with the snapshot recipe (the historical target) keeps apt-retry.
        with tempfile.TemporaryDirectory(prefix='cold-inputs-') as temp:
            tree = pathlib.Path(temp)
            (tree / 'ci').mkdir()
            (tree / 'ci/oracle-inputs.lock').write_text('')
            self.assertEqual(COLD.source_inputs(tree),
                             ('ci/oracle.Containerfile', 'ci/oracle-inputs', 'ci/oracle-inputs.lock', 'ci/packages.txt',
                              'ci/oracle-binaries.lock', 'ci/oracle-image', 'tools/in-container'))
            (tree / 'ci/oracle-inputs.lock').unlink()
            self.assertIn('ci/apt-retry', COLD.source_inputs(tree))
        self.assertIn('source_inputs(source)', (HERE / 'cold.py').read_text())

    def test_offline_recipe_order(self):
        # The locked-inputs recipe copies the fetched files in and installs those files as local archives; it
        # acquires nothing, so no acquisition comes before the source switch. Whether the install also says
        # --no-download does not decide it: the files it names do.
        text = (HERE.parents[2] / 'ci/oracle.Containerfile').read_text()
        for recipe in (text, text.replace('$apt install -y', '$apt install --no-download -y')):
            order = COLD.recipe_order(recipe)
            self.assertTrue(order['offline'])
            self.assertLess(order['copy_line'], order['install_line'])
            self.assertFalse(order['first_acquisition_before_switch'])
        # An install that names a package as well as the files would fetch it: not the offline recipe.
        for fetching in (text.replace('/pins/debs/*.deb', 'tmux'), text.replace('/pins/debs/*.deb', 'tmux /pins/debs/*.deb')):
            with self.assertRaises(ValueError):
                COLD.recipe_order(fetching)

    def test_only_build_has_network_and_only_inspection_runs_containers(self):
        real, work = pathlib.Path('/engine'), pathlib.Path('/work')
        network = 'pasta:--ipv4-only,--outbound-if4,test0'
        build = COLD.engine_argv(real, work, ['build', '--memory', '12g', '--memory-swap', '12g', '.'], 'build', network)
        for option in ('--no-cache', '--pull=always', '--layers=false', '--network=' + network):
            self.assertIn(option, build)
        self.assertEqual(build[:6], ['/engine', '--root', '/work/store', '--runroot', '/work/runroot', '--storage-driver=vfs'])
        for phase in ('dry', 'pins'):
            with self.assertRaises(ValueError):
                COLD.engine_argv(real, work, ['build', '.'], phase, network)
        run = COLD.engine_argv(real, work, ['run', '--rm', '--memory', '12g', 'image', 'cat', '/opt/x'], 'pins', network)
        for option in ('--network=none', '--pull=never', '--memory-swap'):
            self.assertIn(option, run)
        for args in (['pull', 'image'], ['run', '--network=host', 'image'], ['image', 'rm', 'image'],
                     ['run', '--memory', '6g', 'image'], ['run', '--memory-swap=6g', 'image']):
            with self.assertRaises(ValueError):
                COLD.engine_argv(real, work, args, 'pins', network)

    def test_inventory_delta_is_exact_and_rejects_duplicate_names(self):
        self.assertEqual(COLD.package_delta('a=1\nb=2\n', 'a=3\nb=2\n'),
                         {'a': {'expected': '1', 'actual': '3'}})
        self.assertEqual(COLD.package_delta('a=1\n', 'a=1\n'), {})
        for bad in ('a=1\na=1\n', 'a=1\na=2\n'):
            with self.assertRaises(ValueError):
                COLD.package_delta('a=1\n', bad)

    def fixture(self, root):
        source, work = root / 'source', root / 'work'
        source.mkdir()
        work.mkdir()
        real = root / 'engine'
        real.write_text('fixture\n')
        out = root / 'out'
        out.mkdir()
        (out / 'dry.exit').write_text('0\n')
        (out / 'take.exit').write_text('1\n')
        record = ('RECORD repo=warren head=' + COLD.TARGET + ' tree=' + '0' * 40 +
                  ' host=fixture boot=fixture start=2026-12-04T00:00:00Z manifest=' + '0' * 64 +
                  ' keep-going=1 preflight=ok\nSTART oracle-cold-source-order\n'
                  'END oracle-cold-source-order exit=0 secs=0\nSTART oracle-cold-build\n'
                  'END oracle-cold-build exit=0 secs=1\nSTART oracle-cold-package-pin\n'
                  'FAIL oracle-image: the package list is not the pin\n'
                  'FAIL oracle-cold-package-pin packages=fixture binaries-match=True\n'
                  'END oracle-cold-package-pin exit=1 secs=1\n'
                  'RECORD-END worst=1 steps=3 end=2026-12-04T00:00:02Z\n')
        (out / 'cold.record').write_text(record)
        env = dict(COLD_SOURCE=str(source), COLD_WORK=str(work), COLD_RIG=str(HERE), COLD_OUT=str(out),
                   COLD_ENGINE_REAL=str(real), COLD_CPUS='0-3',
                   COLD_BUILD_NETWORK='pasta:--ipv4-only,--outbound-if4,test0')
        (work / 'initial.json').write_text(json.dumps(dict(store_initially_absent=True, input_cache=False)))
        (work / 'source-order.json').write_text(json.dumps(dict(first_acquisition_before_switch=True)))
        (work / 'first-acquisition.json').write_text(json.dumps(dict(live_archive=True)))
        (work / 'build.status').write_text('0\n')
        observation = dict(status=1, packages={'ca-certificates': dict(expected=COLD.EXPECTED_CERT,
                                                                      actual=COLD.PREDICTED_LIVE_CERT)}, binaries_match=True)
        (work / 'pins.json').write_text(json.dumps(observation))
        calls = [dict(phase='build', argv=['build', '--no-cache', '--pull=always']),
                 dict(phase='pins', argv=['load', '-i', 'artifact']),
                 dict(phase='pins', argv=['run', '--network=none', '--pull=never', '--memory-swap', '12g']),
                 dict(phase='pins', argv=['run', '--network=none', '--pull=never', '--memory-swap', '12g'])]
        (work / 'engine-calls.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in calls))
        return env, work, observation, calls

    def test_measured_pin_miss_is_not_infrastructure(self):
        with tempfile.TemporaryDirectory(prefix='cold-score-') as temp:
            env, work, observation, _ = self.fixture(pathlib.Path(temp))
            observation['packages']['openssl'] = dict(expected='3.0.13-0ubuntu3.16', actual='3.0.13-0ubuntu3.18')
            (work / 'pins.json').write_text(json.dumps(observation))
            run_env = dict(os.environ, **env, SHELL='/bin/sh', ENV='', BASH_ENV='')
            argv = [sys.executable, '-I', str(HERE / 'cold.py'), 'verify']
            result = subprocess.run(argv, env=run_env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('FAIL oracle-cold-prediction-miss', result.stdout)
            self.assertNotIn('INFRA', result.stdout + result.stderr)
            (pathlib.Path(env['COLD_OUT']) / 'cold.record').unlink()
            missing = subprocess.run(argv, env=run_env, capture_output=True, text=True, timeout=10)
            self.assertEqual(missing.returncode, 75)
            self.assertIn('INFRA oracle-cold-verify', missing.stdout)

    def test_every_record_verdict_and_marker_is_required(self):
        with tempfile.TemporaryDirectory(prefix='cold-record-') as temp:
            env, _, _, _ = self.fixture(pathlib.Path(temp))
            out = pathlib.Path(env['COLD_OUT'])
            record = (out / 'cold.record').read_text()
            COLD.record_result(record)
            for before, after in (('oracle-cold-source-order exit=0', 'oracle-cold-source-order exit=1'),
                                  ('oracle-cold-build exit=0', 'oracle-cold-build exit=75'),
                                  ('oracle-cold-package-pin exit=1', 'oracle-cold-package-pin exit=0'),
                                  (' preflight=ok', ''), ('worst=1 steps=3', 'worst=0 steps=3'),
                                  ('START oracle-cold-build', 'SKIP oracle-cold-build reason=missing')):
                with self.assertRaises(ValueError, msg=before):
                    COLD.record_result(record.replace(before, after))
            with patch.dict(os.environ, env, clear=True):
                (out / 'take.exit').write_text('0\n')
                with self.assertRaises(ValueError):
                    COLD.verify()

    def test_verifier_accepts_only_the_predicted_red(self):
        with tempfile.TemporaryDirectory(prefix='cold-fixture-') as temp:
            env, work, observation, calls = self.fixture(pathlib.Path(temp))
            with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(io.StringIO()) as output:
                COLD.verify()
                self.assertIn('COLD-WITNESS EXPECTED-RED', output.getvalue())
                for wrong in ('unexpected-package', 'wrong-version', 'binary', 'success'):
                    bad = json.loads(json.dumps(observation))
                    if wrong == 'unexpected-package':
                        bad['packages']['other'] = dict(expected='1', actual='2')
                    elif wrong == 'wrong-version':
                        bad['packages']['ca-certificates']['actual'] = 'newer-unmeasured-version'
                    elif wrong == 'binary':
                        bad['binaries_match'] = False
                    else:
                        bad = dict(status=0, packages={}, binaries_match=True)
                    (work / 'pins.json').write_text(json.dumps(bad))
                    with self.assertRaises(ValueError, msg=wrong):
                        COLD.verify()
                (work / 'pins.json').write_text(json.dumps(observation))
                calls[-1]['argv'].remove('--network=none')
                (work / 'engine-calls.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in calls))
                with self.assertRaises(ValueError):
                    COLD.verify()
                (work / 'deadline.json').write_text('{}')
                with self.assertRaises(ValueError):
                    COLD.verify()


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Witness))
    print('COLD-WITNESS-FIXTURES cases=%d failed=%d errors=%d real-engine=NOT-RUN' %
          (result.testsRun, len(result.failures), len(result.errors)))
    raise SystemExit(not result.wasSuccessful())
