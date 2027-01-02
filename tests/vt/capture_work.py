#!/usr/bin/env python3
"""Count the history records a capture starts to read, and hold what it writes."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {
    'long-line-plain': 800,
    'long-line-escapes-join': 800,
}


def replace_once(text, needle, replacement, label):
    if text.count(needle) != 1:
        raise ValueError(f'expected one {label} site, found {text.count(needle)}')
    return text.replace(needle, replacement, 1)


def instrument(vt_dir):
    codec = vt_dir / 'history_codec.lu'
    text = codec.read_text()
    header = '//! Two-pass screen-line RLE and a reusable, allocation-free scalar reader.\n'
    text = replace_once(text, header, header + 'use std.io\n', 'history_codec header')
    text = replace_once(
        text,
        'fn history_reader_start(mut reader: HistoryReader, history: History, at: int) {\n',
        'fn history_reader_start(mut reader: HistoryReader, history: History, at: int) {\n'
        '    io.write_line("WORK reader-start")\n',
        'history_reader_start',
    )
    codec.write_text(text)


def lose_second_mark(vt_dir):
    """A fault the fixed texts do not hold: a cell's second combining mark is dropped."""
    capture = vt_dir / 'capture.lu'
    capture.write_text(replace_once(
        capture.read_text(),
        '                    else if view.scratch.cells[cell_at].mark2 == 0 { view.scratch.cells[cell_at].mark2 = cp as u32 }\n',
        '',
        'second mark',
    ))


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
        elif line == 'WORK reader-start':
            if active is not None:
                counts[active] += 1
        else:
            raise ValueError(f'unexpected trace line: {line!r}')
    if active is not None or counts.keys() != EXPECTED.keys():
        raise ValueError(f'incomplete trace: {list(counts)}')
    bad = []
    for name, got in counts.items():
        lim = EXPECTED[name]
        print(f'WORK {name} reader-starts={got}<={lim}')
        if got > lim:
            bad.append(f'{name}({got}>{lim})')
    if bad:
        raise ValueError('capture work out of bound: ' + ', '.join(bad))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wolf')
    args = parser.parse_args()
    out = ROOT / 'target/gate'
    out.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='capture-work-', dir=out) as temp:
            src = Path(temp) / 'src'
            shutil.copytree(ROOT / 'src', src)
            instrument(src / 'vt')
            binary = Path(temp) / 'capture-work-rows'
            subprocess.run([args.wolf, 'build', '--deny-warnings', str(src / 'vt/capture_work_rows.lu'),
                            '-o', str(binary)], check=True, timeout=120)
            result = subprocess.run([str(binary), 'work'], capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise ValueError(f'work exited {result.returncode}: {result.stderr.strip()}')
            observations(result.stdout)
        with tempfile.TemporaryDirectory(prefix='capture-equiv-', dir=out) as temp:
            binary = Path(temp) / 'capture-equiv'
            subprocess.run([args.wolf, 'build', '--deny-warnings', str(ROOT / 'src/vt/capture_work_rows.lu'),
                            '-o', str(binary)], check=True, timeout=120)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
            if result.returncode or 'PASS capture-work-equivalence' not in result.stdout:
                raise ValueError(f'equiv exited {result.returncode}: {result.stdout.strip()} {result.stderr.strip()}')
            print(result.stdout.strip())
        with tempfile.TemporaryDirectory(prefix='capture-planted-', dir=out) as temp:
            src = Path(temp) / 'src'
            shutil.copytree(ROOT / 'src', src)
            lose_second_mark(src / 'vt')
            binary = Path(temp) / 'capture-planted'
            subprocess.run([args.wolf, 'build', '--deny-warnings', str(src / 'vt/capture_work_rows.lu'),
                            '-o', str(binary)], check=True, timeout=120)
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
            # DIFFERS is printed by the comparison, which runs only once the fixed texts have passed.
            if result.returncode == 0 or not result.stdout.startswith('DIFFERS '):
                raise ValueError(f'the comparison missed a lost mark: exit {result.returncode}: {result.stdout.strip()}')
            print('PASS capture-comparison-sees-a-lost-mark')
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f'FAIL capture-work: {error}')
        return 1
    print('PASS capture-work')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
