#!/usr/bin/env python3
"""Check row movement separately from how many copies it executes.

The work row instruments the executed scalar store and block call in a scratch
copy of the VT module. The uninstrumented binary or interpreter runs the
cell/lineage/damage equivalence row. No timing or production counters.
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CASES = {'full-up': 1840, 'full-down': 1840, 'region-up': 21, 'region-down': 21,
         'full-clear': 0, 'clamped-clear': 0}


def replace_one(path, pattern, extend, *, required=True):
    text = path.read_text()
    text, count = re.subn(pattern, extend, text, flags=re.M)
    if count != 1 and (required or count != 0):
        raise ValueError(f'{path.name}: expected one observed copy site, found {count}')
    if count:
        # The trace uses the standard I/O module only in the scratch package.
        text = re.sub(r'^(?://!.*\n)+', r'\g<0>use std.io\n', text, count=1)
        path.write_text(text)


def instrument(vt):
    replace_one(vt / 'feed.lu', r'^    screen\.cells\[to\] = screen\.cells\[from\]$',
                r'\g<0>\n    io.write_line("MOVE scalar")')
    block = vt / 'scroll_cells.lu'
    if block.exists():
        # Derive the reported length from the executed range, not the fixture.
        replace_one(block, r'^(    )\(mut screen\.cells\)\.copy_within\(([^.]+)\.\.([^,]+), [^\n]+\)$',
                    lambda m: f'{m[1]}let observed_cells = ({m[3]}) - ({m[2]})\n'
                              f'{m[0]}\n{m[1]}io.write_line("MOVE block {{observed_cells}}")', required=False)


def run(command):
    result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=120)
    if result.returncode:
        for line in (result.stdout + result.stderr).splitlines():
            print('  ' + line)
        raise ValueError(f'command exited {result.returncode}')
    return result.stdout


def count_work(text):
    observations = {}
    case = None
    for line in text.splitlines():
        if line.startswith('BEGIN ') and case is None:
            case = line[6:]
            if case in observations:
                raise ValueError(f'duplicate case: {case}')
            observations[case] = (0, [])
        elif case is not None and line == 'END-CASE ' + case:
            case = None
        elif case is not None and line == 'MOVE scalar':
            count, sizes = observations[case]
            observations[case] = (count + 1, sizes)
        elif case is not None and re.fullmatch(r'MOVE block \d+', line):
            observations[case][1].append(int(line[11:]))
        else:
            raise ValueError(f'unexpected trace line: {line!r}')
    if case is not None or observations.keys() != CASES.keys():
        raise ValueError(f'incomplete trace: {list(observations)}')
    for name, (scalar, blocks) in observations.items():
        print(f'WORK {name} scalar={scalar} blocks={len(blocks)} block-cells={sum(blocks)}')
    bad = [name for name, cells in CASES.items() if observations[name] != (0, [cells] if cells else [])]
    if bad:
        raise ValueError('not exactly one block for each nonempty move: ' + ', '.join(bad))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('row', choices=('scroll-work', 'scroll-equivalence', 'scroll-lupin'))
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.row == 'scroll-work':
            wolf, = args.command
            out = ROOT / 'target/gate'
            out.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='scroll-work-', dir=out) as temp:
                src = Path(temp) / 'src'
                # The private entry uses VT's relative imports and member discovery.
                shutil.copytree(ROOT / 'src', src)
                instrument(src / 'vt')
                binary = Path(temp) / 'scroll-rows'
                run([wolf, 'build', '--deny-warnings', str(src / 'vt/scroll_rows.lu'), '-o', str(binary)])
                count_work(run([str(binary), 'work']))
        else:
            text = run(args.command).strip()
            if text != 'SCROLL-EQUIVALENT cases=254':
                raise ValueError(f'missing complete observation: {text!r}')
            print(text)
        print(f'PASS {args.row}')
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f'FAIL {args.row} {error}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
