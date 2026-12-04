#!/usr/bin/env python3
"""Separate recorded capture provenance from one approved runtime correction.

This is an exact inventory transition, not a package exclusion or a general
same-binary compatibility rule. Expected screens and historical manifests are
never rewritten here. The Linux gate must still compare the live reference's
screens strictly against those same frozen bytes.
"""
import copy
import hashlib
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[2]
CAPTURE_PACKAGES = '8eaab4f45f24f764fa32d47d571dccb60bb579da433341f1d1f439dd278f7622'
CAPTURE_ORACLE = '8d6d781805e6840a6a6becb059453cfa166fb7d53424fd4a89289ad827b7e992'
RUNTIME_PACKAGES = '897116d199d644d6f38b9beb5913920ca3573a2a9477b7c8ece242ce9d9a36a4'
BINARIES = 'c1bf425a70ac9439f374cfe8e62981aebccd5ce8d67d5289fd6b8f83a9d85f78'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, why):
    if not ok:
        raise ValueError(why)


def validate(root=ROOT):
    archived = root / 'tests/vt/reference/environment'
    old_packages = (archived / 'capture-packages.txt').read_bytes()
    old_oracle = (archived / 'capture-oracle.toml').read_bytes()
    require(digest(old_packages) == CAPTURE_PACKAGES, 'recorded capture inventory changed')
    require(digest(old_oracle) == CAPTURE_ORACLE, 'recorded capture oracle configuration changed')
    before = b'ca-certificates=20260816ubuntu0.24.04.2\n'
    after = b'ca-certificates=20260816ubuntu0.24.04.1\n'
    require(old_packages.count(before) == 1, 'capture certificate entry is not unique')
    current = (root / 'ci/packages.txt').read_bytes()
    require(current == old_packages.replace(before, after) and digest(current) == RUNTIME_PACKAGES,
            'runtime inventory is not the exact approved certificate correction')
    captured_cfg = tomllib.loads(old_oracle.decode())
    runtime_cfg = tomllib.loads((root / 'warren-oracle.toml').read_text())
    expected_cfg = copy.deepcopy(captured_cfg)
    expected_cfg['container']['packages_sha256'] = RUNTIME_PACKAGES
    require(runtime_cfg == expected_cfg, 'base, snapshot, binary or other oracle declaration changed')
    require(digest((root / 'ci/oracle-binaries.lock').read_bytes()) == BINARIES,
            'recorded oracle binary pins changed')
    require(captured_cfg['container']['packages_sha256'] == CAPTURE_PACKAGES and
            captured_cfg['container']['binary_manifest_sha256'] == BINARIES,
            'capture manifest does not bind its original inventories')
    return {'warren-oracle.toml': CAPTURE_ORACLE, 'ci/packages.txt': CAPTURE_PACKAGES,
            'ci/oracle-binaries.lock': BINARIES}


if __name__ == '__main__':
    try:
        validate()
        print('PASS reference-environment exact-certificate-correction capture-provenance-preserved')
    except (OSError, ValueError, KeyError) as error:
        print('FAIL reference-environment ' + str(error))
        raise SystemExit(1)
