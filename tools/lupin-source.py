#!/usr/bin/env python3
"""Stage warren sources for lupin 0.1.63, which has no List.copy_within."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]


def main():
    # Keep package-relative imports and entry names. Replace just the kernel;
    # nothing in the production package or compiler's input is overwritten.
    source = ROOT / 'src'
    member = Path('vt/scroll_cells.lu')
    if not (source / member).is_file():
        raise SystemExit('FAIL lupin-source: missing compiler scroll kernel')
    staged = ROOT / 'target/lupin/src'
    if staged.exists():
        shutil.rmtree(staged)
    shutil.copytree(source, staged, ignore=shutil.ignore_patterns('.lu-cache'))
    shutil.copyfile(ROOT / 'tests/vt/scroll_cells_lupin.lu', staged / member)
    print('PASS lupin-source: scalar scroll kernel only')


if __name__ == '__main__':
    main()
