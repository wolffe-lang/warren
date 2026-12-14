#!/usr/bin/env python3
"""Count actual column visits by the coordinate count walk in a scratch build."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {'full-narrow': 0, 'full-wide': 0, 'short-wrap': 0,
            'partial': 0, 'blank': 0, 'one-column': 1}
VISIT = 'VISIT history count column'


def instrument(codec):
    text = codec.read_text()
    member = '//! Two-pass screen-line RLE and a reusable, allocation-free scalar reader.\n'
    count_site = '            total += history_natural_width(screen, cols, (row - 1) * cols + col)\n'
    if text.count(member) != 1 or text.count(count_site) != 1:
        raise ValueError('expected one history count site')
    codec.write_text(text.replace(member, member + 'use std.io\n').replace(
        count_site, count_site + f'            io.write_line("{VISIT}")\n'))


def observations(output):
    counts = {}
    active = None
    for line in output.splitlines():
        if line.startswith('BEGIN ') and active is None:
            active = line[6:]
            if active not in EXPECTED or active in counts:
                raise ValueError(f'unexpected case: {active}')
            counts[active] = 0
        elif active is not None and line == 'END-CASE ' + active:
            active = None
        elif line == VISIT:
            # Feed builds the fixture before BEGIN and may itself wrap a row.
            if active is not None:
                counts[active] += 1
        else:
            raise ValueError(f'unexpected trace line: {line!r}')
    if active is not None or counts.keys() != EXPECTED.keys():
        raise ValueError(f'incomplete trace: {list(counts)}')
    for name, count in counts.items():
        print(f'WORK {name} count-columns={count} expected={EXPECTED[name]}')
    bad = [name for name, count in counts.items() if count != EXPECTED[name]]
    if bad:
        raise ValueError('wrong count-column visits: ' + ', '.join(bad))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wolf')
    args = parser.parse_args()
    out = ROOT / 'target/gate'
    out.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='history-coordinate-work-', dir=out) as temp:
            src = Path(temp) / 'src'
            shutil.copytree(ROOT / 'src', src)
            instrument(src / 'vt/history_codec.lu')
            binary = Path(temp) / 'history-extent-rows'
            subprocess.run([args.wolf, 'build', '--deny-warnings', str(src / 'vt/history_extent_rows.lu'),
                            '-o', str(binary)], check=True, timeout=120)
            result = subprocess.run([str(binary), 'work'], capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise ValueError(f'row exited {result.returncode}: {result.stderr.strip()}')
            observations(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f'FAIL history-coordinate-work: {error}')
        return 1
    print('PASS history-coordinate-work')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
