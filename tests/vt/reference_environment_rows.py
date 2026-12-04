#!/usr/bin/env python3
"""Exact runtime transition; frozen provenance and expected screens stay old."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('reference_environment', ROOT / 'tools/vt/reference_environment.py')
ENV = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ENV)


class ReferenceEnvironment(unittest.TestCase):
    def test_runtime_matches_capture_qualified_inventory(self):
        try:
            bindings = ENV.validate(ROOT)
        except ValueError as error:
            self.fail(str(error))
        captured = json.loads((ROOT / 'tests/vt/reference/index.json').read_text())
        self.assertEqual(bindings, captured['pins'])
        parser = json.loads((ROOT / 'tests/vt/parser-reference/manifest.json').read_text())
        self.assertEqual(parser['packages_sha256'], ENV.CAPTURE_PACKAGES)

    def test_capture_manifests_are_untouched(self):
        for name, expected in [('tests/vt/reference/index.json', 'f879f2f9d639d47e50ee8df49ea972895bbb79714a9bf8a049ebac497efbe6ca'),
                               ('tests/vt/parser-reference/manifest.json', '40d55953eaf8eb0e18b9769457474de5381f7226ee5cfaaf7a91c08ce895b7f4')]:
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), expected)

    def test_no_other_package_or_oracle_change_is_admitted(self):
        with tempfile.TemporaryDirectory(prefix='reference-environment-') as temp:
            root = Path(temp)
            archive = root / 'tests/vt/reference/environment'
            archive.mkdir(parents=True)
            (root / 'ci').mkdir()
            for name in ('capture-packages.txt', 'capture-oracle.toml'):
                (archive / name).write_bytes((ROOT / 'tests/vt/reference/environment' / name).read_bytes())
            packages = (archive / 'capture-packages.txt').read_bytes().replace(
                b'ca-certificates=20260816ubuntu0.24.04.2\n', b'ca-certificates=20260816ubuntu0.24.04.1\n')
            oracle = (archive / 'capture-oracle.toml').read_text().replace(ENV.CAPTURE_PACKAGES, ENV.RUNTIME_PACKAGES)
            binary = (ROOT / 'ci/oracle-binaries.lock').read_bytes()
            (root / 'ci/packages.txt').write_bytes(packages)
            (root / 'warren-oracle.toml').write_text(oracle)
            (root / 'ci/oracle-binaries.lock').write_bytes(binary)
            ENV.validate(root)
            for wrong in (packages + b'extra=1\n', packages.replace(b'openssl=3.0.13-0ubuntu3.16', b'openssl=3.0.13-0ubuntu3.18')):
                (root / 'ci/packages.txt').write_bytes(wrong)
                with self.assertRaises(ValueError): ENV.validate(root)
            (root / 'ci/packages.txt').write_bytes(packages)
            for wrong in (oracle.replace('20261101T000000Z', '20261106T000000Z'), oracle.replace('version = "390"', 'version = "391"')):
                (root / 'warren-oracle.toml').write_text(wrong)
                with self.assertRaises(ValueError): ENV.validate(root)
            (root / 'warren-oracle.toml').write_text(oracle)
            (root / 'ci/oracle-binaries.lock').write_bytes(binary + b'changed\n')
            with self.assertRaises(ValueError): ENV.validate(root)
            (root / 'ci/oracle-binaries.lock').write_bytes(binary)
            (archive / 'capture-packages.txt').write_bytes(packages)
            with self.assertRaises(ValueError): ENV.validate(root)


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ReferenceEnvironment))
    print('REFERENCE-ENVIRONMENT cases=%d failed=%d errors=%d screens-rewritten=0' %
          (result.testsRun, len(result.failures), len(result.errors)))
    raise SystemExit(not result.wasSuccessful())
