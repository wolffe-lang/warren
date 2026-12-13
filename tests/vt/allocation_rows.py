#!/usr/bin/env python3
"""Permanent native allocation controls plus explicitly qualified pure tiers."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[2]
COUNTS = (0, 1, 2, 8, 16, 32)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def named(name, check, *args, **kwargs):
    """Run one observation's check, naming the observation in a failure."""
    try:
        return check(*args, **kwargs)
    except ValueError as error:
        raise ValueError('%s: %s' % (name, error)) from error


def check_observation(code, text, row, negative=False):
    lines = text.splitlines()
    require(not any(line.lstrip().startswith('SKIP ') for line in lines), 'skipped observation')
    failures = [line.split()[1] for line in lines if line.lstrip().startswith('FAIL ')]
    if negative:
        require(code == 1 and failures == [row], 'negative control did not produce its exact named rejection')
    else:
        require(code == 0 and not failures and any(re.match(r'^PASS ' + re.escape(row) + r'(?:\s|$)', line)
                                                 for line in lines), 'missing named passing observation')


def rss_relation(rows):
    expected = {(style, count, take) for style in ('plain', 'take', 'copy') for count in COUNTS for take in range(3)}
    actual = [(r['style'], r['panes'], r['take']) for r in rows]
    require(len(actual) == len(expected) and set(actual) == expected, 'missing or duplicated RSS take')
    require(all(0 <= r['child_floor'] < r['peak'] <= 268435456 for r in rows), 'RSS observation lacks a useful floor or exceeds the fixed safety bound')
    medians = {style: {count: int(statistics.median(r['peak'] for r in rows if r['style'] == style and r['panes'] == count))
                       for count in COUNTS} for style in ('plain', 'take', 'copy')}
    growth = {style: values[32] - values[1] for style, values in medians.items()}
    gap = growth['copy'] - growth['take']
    require(growth['take'] > 0 and gap > 0, 'forced-copy RSS control is not sensitive')
    require(2 * abs(growth['plain'] - growth['take']) < gap, 'current RSS slope is not closer to single-owner transfer than forced copying')
    return medians, growth


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('slot', 'life', 'compose', 'measure', 'wolf', 'lupin'):
        parser.add_argument('--' + flag, required=True)
    args = parser.parse_args()
    out = ROOT / 'target/gate/allocation-observations'
    out.mkdir(parents=True, exist_ok=True)
    home, temp = out / 'home', out / 'tmp'
    home.mkdir(exist_ok=True); temp.mkdir(exist_ok=True)
    env = dict(os.environ, HOME=str(home), TMPDIR=str(temp), SHELL='/bin/sh', ENV='', BASH_ENV='')

    def observe(name, command, row, negative=False):
        result = subprocess.run(list(map(str, command)), cwd=ROOT, env=env, capture_output=True, text=True)
        (out / (name + '.log')).write_text(result.stdout + result.stderr)
        # The child's lines reach the console before they are checked, so a red
        # observation's own FAIL line says what went wrong. A negative control's
        # expected rejection is marked as one.
        for line in result.stdout.splitlines():
            print(('CONTROL-REJECTED ' + line) if negative and line.startswith('FAIL ') else line, flush=True)
        named(name, check_observation, result.returncode, result.stdout, row, negative)
        if negative:
            print('PASS ' + name + ' exact-rejection=' + row, flush=True)
        return result.stdout

    observe('pane-slot-current-input', [args.slot, 'input', 'plain', '1'], 'pane-slot-input-reserved')
    observe('pane-slot-current-owner', [args.slot, 'owner', 'plain', '32'], 'pane-slot-single-owner')
    observe('pane-slot-unreserved-control', [args.slot, 'input', 'unreserved', '1'], 'pane-slot-input-reserved', True)
    observe('pane-slot-forced-copy-control', [args.slot, 'owner', 'copy', '32'], 'pane-slot-single-owner', True)
    rows = []
    for style in ('plain', 'take', 'copy'):
        for count in COUNTS:
            for take in range(3):
                text = observe('rss-%s-%d-%d' % (style, count, take),
                               [args.measure, args.slot, 'rss', style, str(count)], 'pane-slot-baseline')
                match = re.search(r'^MEASURE process exit=0 signal=0 wall-nanoseconds=(\d+) peak-rss-bytes=(\d+) child-before-exec-peak-rss-bytes=(\d+) parent-inherited-peak-rss-bytes=(\d+)', text, re.M)
                require(match is not None, 'rss-%s-%d-%d: missing real child RSS observation' % (style, count, take))
                wall, peak, floor, parent = map(int, match.groups())
                rows.append(dict(style=style, panes=count, take=take, peak=peak, child_floor=floor, parent_floor=parent, wall_ns=wall))
    medians, growth = rss_relation(rows)
    (ROOT / 'target/gate/pane-slot-rss.json').write_text(json.dumps(dict(takes=rows, medians=medians, growth=growth), indent=2) + '\n')
    print('MEASURE pane-slot-rss medians=' + json.dumps(medians, sort_keys=True) + ' slope-numerators=' + json.dumps(growth, sort_keys=True) + ' denominator=31 same-host-control=true', flush=True)
    print('PASS pane-slot-rss-1-to-32 single-owner-relation sensitive-forced-copy-control', flush=True)
    observe('compose-turn', [args.life, 'scoped', '32'], 'compose-turn-retained')
    observe('compose-unscoped', [args.life, 'unscoped', '32'], 'compose-unscoped-control')
    for kind in ('damage', 'floats', 'shadows'):
        observe('compose-round-' + kind, [args.compose, '--round-lifetime', kind], 'compose-rounds-peak')

    spec = importlib.util.spec_from_file_location('allocation_checked_validation', ROOT / 'tests/vt/checked_rows.py')
    checked = importlib.util.module_from_spec(spec); spec.loader.exec_module(checked)
    pin = tomllib.loads((ROOT / 'wolf-toolchain.toml').read_text())['wolf']
    for name, entry, argv, row in [
        ('checked-slot-bytes', 'pane_slot_probe', ['input-bytes', 'plain', '1'], 'pane-slot-input-bytes'),
        ('checked-compose-turn', 'compose_lifetime_probe', ['scoped', '1'], 'compose-turn-retained')]:
        command = [args.wolf, 'conform-run', 'src/' + entry + '.lu', '--json', '--checked', '--deny-warnings']
        command += ['--argv-hex=' + value.encode().hex() for value in [entry] + argv]
        result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
        (out / (name + '.json')).write_text(result.stdout)
        (out / (name + '.stderr')).write_text(result.stderr)
        require(result.returncode == 0, name + ': checked observation command failed')
        record = json.loads(result.stdout); named(name, checked.validate, record, pin)
        print(record['stdout_inline'], end='', flush=True)
        named(name, check_observation, 0, record['stdout_inline'], row)
        print('PASS ' + name + ' explicit-conform-run-checked', flush=True)
    print('NOTE checked-slot-allocation UNMEASURED on this tier; wolf-lang#1300', flush=True)
    lupin_src = Path(os.environ.get('LUPIN_SRC', ROOT / 'src'))
    observe('lupin-slot', [args.lupin, 'run', lupin_src / 'pane_slot_probe.lu', 'input', 'plain', '1'], 'pane-slot-input-reserved')
    observe('lupin-compose-turn', [args.lupin, 'run', lupin_src / 'compose_lifetime_probe.lu', 'scoped', '1'], 'compose-turn-retained')
    print('ALLOCATION-ROWS native-controls=10 checked-functional=2 lupin=2 failed=0', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as error:
        print('FAIL allocation-rows ' + str(error), flush=True)
        raise SystemExit(1)
