#!/usr/bin/env python3
"""Fixed-image rig fixtures. No engine, container or network is started."""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('oracle_fixed_fixture', HERE / 'fixed.py')
FIXED = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIXED)


class FixedRig(unittest.TestCase):
    def test_offline_flags_are_normalized_not_weakened(self):
        self.assertEqual(FIXED.normalize_run(['--network=none', '--pull', 'never', '--rm', 'image']), ['--rm', 'image'])
        for args in (['--network=host'], ['--network', 'pasta'], ['--pull=always'], ['--network']):
            with self.assertRaises(ValueError):
                FIXED.normalize_run(args)

    def test_input_identity_includes_the_inputs_lock_policy_and_pins(self):
        with patch.dict(os.environ, COLD_SOURCE_HEAD='a' * 40, COLD_RIG=str(HERE)):
            value = FIXED.inputs(HERE.parents[2])
        names = {item['path'] for item in value['files']}
        for name in ('.dockerignore', 'ci/build-network.py', 'ci/oracle-image', 'ci/oracle.Containerfile',
                     'ci/oracle-inputs', 'ci/oracle-inputs.lock', 'ci/packages.txt', 'ci/oracle-binaries.lock',
                     'wolf-toolchain.toml'):
            self.assertIn(name, names)
        lock = next(item for item in value['files'] if item['path'] == 'ci/oracle-inputs.lock')
        self.assertEqual(lock['sha256'], hashlib.sha256((HERE.parents[2] / 'ci/oracle-inputs.lock').read_bytes()).hexdigest())

    def test_measured_pin_failure_is_nonzero_not_infrastructure(self):
        with tempfile.TemporaryDirectory(prefix='fixed-pins-') as temp:
            root = pathlib.Path(temp)
            source, work = root / 'source', root / 'work'
            (source / 'ci').mkdir(parents=True)
            (source / 'target/oracle').mkdir(parents=True)
            (work / 'artifact').mkdir(parents=True)
            (work / 'artifact/oracle-image.tar').write_text('fixture image data\n')
            (source / 'ci/packages.txt').write_text('a=1\n')
            (source / 'ci/oracle-binaries.lock').write_text('binary\n')
            (source / 'target/oracle/oracle-packages.txt').write_text('a=1\n')
            (source / 'target/oracle/oracle-binaries.txt').write_text('binary\n')
            (source / 'target/oracle/image-id.txt').write_text('fixture-image-id\n')
            env = dict(COLD_SOURCE_HEAD='a' * 40, COLD_RIG=str(HERE), COLD_CPUS='0-5')
            with patch.dict(os.environ, env), patch.object(FIXED, 'ctx', return_value=(source, work, HERE, root / 'engine', '0-5', 'unused')):
                (work / 'artifact.sha256').write_text(FIXED.sha(work / 'artifact/oracle-image.tar') + '\n')
                with patch.object(FIXED.common(), 'capture', return_value=0), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(FIXED.inspect('cold-pins', work, work), 0)
                (source / 'target/oracle/oracle-packages.txt').write_text('a=2\n')
                with patch.object(FIXED.common(), 'capture', return_value=1), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(FIXED.inspect('cold-pins', work, work), 1)
                    self.assertIn('FAIL oracle-fixed-cold-pins measured-pin-mismatch', out.getvalue())
                    self.assertNotIn('INFRA', out.getvalue())
                with patch.object(FIXED.common(), 'capture', return_value=75), self.assertRaises(ValueError):
                    FIXED.inspect('cold-pins', work, work)

    @staticmethod
    def approved_inputs(producer):
        # The recorded producer's inputs with only the approved acceptance pin changed: the one current
        # tree its artifact may be reused for. The tests run against this, not against the live tree.
        current = copy.deepcopy(producer['inputs'])
        pin = next(item for item in current['files'] if item['path'] == 'ci/packages.txt')
        pin['sha256'] = '897116d199d644d6f38b9beb5913920ca3573a2a9477b7c8ece242ce9d9a36a4'
        return current

    def test_reused_producer_inputs_allow_only_the_approved_acceptance_pin(self):
        producer = json.loads((HERE / 'producer.json').read_text())
        prior = producer['inputs']
        with patch.dict(os.environ, COLD_SOURCE_HEAD='b' * 40, COLD_RIG=str(HERE)):
            current = self.approved_inputs(producer)
            FIXED.require_reuse_inputs(prior, current, producer)
            for name, field in [('ci/bootstrap/unpack', 'mode'), ('ci/build-network.py', 'sha256'),
                                ('ci/oracle-binaries.lock', 'sha256'), ('ci/packages.txt', 'sha256')]:
                wrong = copy.deepcopy(current)
                item = next(value for value in wrong['files'] if value['path'] == name)
                item[field] = '0755' if field == 'mode' else '0' * 64
                with self.assertRaises(ValueError): FIXED.require_reuse_inputs(prior, wrong, producer)
            for field in ('head', 'tag'):
                wrong = dict(prior, **{field: 'different'})
                with self.assertRaises(ValueError): FIXED.require_reuse_inputs(wrong, current, producer)

    def test_the_live_tree_refuses_the_recorded_producer(self):
        # The image is now built from locked inputs with no network: its recipe, builder and build context
        # are not the producer's, so its artifact is never reused here and a fresh cold build is required.
        producer = json.loads((HERE / 'producer.json').read_text())
        with patch.dict(os.environ, COLD_SOURCE_HEAD='b' * 40, COLD_RIG=str(HERE)):
            live = FIXED.inputs(HERE.parents[2])
            with self.assertRaisesRegex(ValueError, 'fresh cold build required'):
                FIXED.require_reuse_inputs(producer['inputs'], live, producer)

    def test_original_record_and_artifact_cannot_be_relabelled_or_changed(self):
        with tempfile.TemporaryDirectory(prefix='fixed-origin-') as temp:
            root = pathlib.Path(temp)
            evidence = root / 'work/producer-evidence'
            evidence.mkdir(parents=True)
            (root / 'work/artifact').mkdir()
            (root / 'rig').mkdir()
            producer = json.loads((HERE / 'producer.json').read_text())
            raw = json.dumps(producer['inputs']).encode()
            (evidence / 'fixed-inputs.json').write_bytes(raw)
            (evidence / 'fixed.record').write_bytes(b'fixture original red record\n')
            (evidence / 'take.exit').write_text('1\n')
            artifact = root / 'work/artifact/oracle-image.tar'
            artifact.write_bytes(b'fixture artifact, not an image\n')
            producer['record_sha256'] = hashlib.sha256((evidence / 'fixed.record').read_bytes()).hexdigest()
            producer['artifact_sha256'] = hashlib.sha256(artifact.read_bytes()).hexdigest()
            producer['work_files'] = {'fixed-inputs.json': hashlib.sha256(raw).hexdigest()}
            registry = (json.dumps(producer) + '\n').encode()
            (root / 'rig/producer.json').write_bytes(registry)
            (root / 'work/producer-origin.json').write_bytes(registry)
            (root / 'work/artifact.sha256').write_text(producer['artifact_sha256'] + '\n')
            with patch.dict(os.environ, COLD_SOURCE_HEAD='b' * 40, COLD_RIG=str(HERE)):
                FIXED.common()
            with patch.dict(os.environ, COLD_SOURCE_HEAD='b' * 40, COLD_RIG=str(HERE)), patch.object(FIXED, 'rig', return_value=root / 'rig'), \
                    patch.object(FIXED, 'inputs', return_value=self.approved_inputs(producer)):
                FIXED.verify_producer(HERE.parents[2], root / 'work')
                for path, wrong in [(evidence / 'take.exit', b'0\n'),
                                    (evidence / 'fixed.record', b'fixture green record\n'),
                                    (evidence / 'fixed-inputs.json', raw + b' '),
                                    (artifact, b'different artifact\n'),
                                    (root / 'work/producer-origin.json', registry + b' ')]:
                    old = path.read_bytes()
                    path.write_bytes(wrong)
                    with self.assertRaises(ValueError): FIXED.verify_producer(HERE.parents[2], root / 'work')
                    path.write_bytes(old)

    def test_imported_and_cold_pin_labels_stay_distinct(self):
        with tempfile.TemporaryDirectory(prefix='fixed-label-') as temp:
            work = pathlib.Path(temp)
            self.assertEqual(FIXED.primary_pin_name(work), 'cold-pins')
            (work / 'producer-origin.json').write_text('{}')
            self.assertEqual(FIXED.primary_pin_name(work), 'imported-pins')

    def test_every_inner_gate_verdict_and_new_row_is_required(self):
        names = ['oracle-image', 'container-limits', 'reference-environment', 'reference-environment-rows',
                 'toolchain', 'oracle-bootstrap-rows', 'oracle-witness-rows',
                 'oracle-fixed-rig-rows', 'client-rows', 'fresh-fuzz-native', 'fresh-fuzz-wide-break']
        rows = ['oracle-bootstrap-snapshot-only', 'oracle-snapshot-package-pin', 'oracle-no-live-archive', 'oracle-bootstrap-bad-digest',
                'oracle-bootstrap-cache-key', 'oracle-image-pin-mismatch']
        text = ''.join('START %s\nEND %s exit=0 secs=1\n' % (name, name) for name in names)
        text += ''.join('  PASS %s\n' % row for row in rows)
        self.assertEqual(len(FIXED.check_gate_log(text)), len(names))
        native_names = ['reference-environment', 'reference-environment-rows', 'toolchain', 'oracle-bootstrap-rows', 'oracle-witness-rows', 'oracle-fixed-rig-rows', 'client-rows']
        native = ''.join('START %s\nEND %s exit=0 secs=1\n' % (name, name) for name in native_names)
        native += ''.join('  PASS %s\n' % row for row in rows)
        self.assertEqual(len(FIXED.check_gate_log(native, 'macos')), len(native_names))
        with self.assertRaises(ValueError):
            FIXED.check_gate_log(native, 'linux')
        for before, after in (('oracle-bootstrap-rows exit=0', 'oracle-bootstrap-rows exit=1'),
                              ('START container-limits\n', ''), ('  PASS oracle-no-live-archive\n', ''),
                              ('START reference-environment\nEND reference-environment exit=0 secs=1\n', ''),
                              ('  PASS oracle-snapshot-package-pin\n', ''),
                              ('END fresh-fuzz-wide-break exit=0 secs=1\n', ''),
                              ('START client-rows', 'SKIP client-rows reason=missing')):
            with self.assertRaises(ValueError, msg=before):
                FIXED.check_gate_log(text.replace(before, after))
        with self.assertRaises(ValueError):
            FIXED.check_gate_log(text + 'FAIL hidden-row\n')


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(FixedRig))
    print('ORACLE-FIXED-FIXTURES cases=%d failed=%d errors=%d real-engine=NOT-RUN' %
          (result.testsRun, len(result.failures), len(result.errors)))
    raise SystemExit(not result.wasSuccessful())
