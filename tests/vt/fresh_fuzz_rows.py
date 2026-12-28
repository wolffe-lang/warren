#!/usr/bin/env python3
"""The fresh drive uses the owned generator and refuses oversized work."""
from pathlib import Path
from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import json
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests/vt'))
sys.path.insert(0, str(ROOT / 'tools/corpus'))
import fresh_fuzz
from fresh_fuzz import generated, profile_settings, select_cases
import fuzz


def exercise_observation_plan(out, conflicting, *, unclassified=False):
    """Run the real case loop with nine possible exclusions and simulated reports."""
    for path in ('tools/oracle', 'tests/vt', 'tools/vt', 'tests/vt/probes'):
        sys.path.insert(0, str(ROOT / path))
    import run as oracle
    import screen
    import origin_fixture
    import erase_extent_fixture
    import repair_background_fixture
    import legacy_black_fixture
    import dch_tail_fixture
    import report_fixture
    import chunking_suite
    import corpus_properties

    class FrameConflict(oracle.OracleError):
        def __init__(self, row):
            super().__init__('print and checksums disagree')
            self.row = row

    observations, jobs = [], []
    candidates = {f'fresh-{i:04d}': bytes([i]) for i in range(1, 10)}
    frame = {'modes': {'synchronized-output': '?'}, 'cursor': {'row': 1, 'col': 1}}
    native_result = SimpleNamespace(returncode=0, stdout=b'native', stderr=b'')

    def trace(data):
        return {'reference_exclusions': [{'name': 'DCH-tail-wide-report', 'row': 1,
                                          'screen': 0, 'col': 45, 'offset': 0}],
                'active_alternate': False, 'cursor': [1, 1]}

    def observe_reference(_display, source, _cols, _rows, work):
        seed = source.read_bytes()[0]
        observations.append((seed, work.name))
        if seed <= conflicting:
            raise FrameConflict(1)
        if unclassified and seed == 8:
            raise FrameConflict(2)
        if unclassified and seed == 9:
            raise oracle.OracleError('unexpected title answer')
        return frame

    class Display:
        launches = 0
        retries = ()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def rate_problem(self):
            return None

    def native_run(args, **kwargs):
        jobs.append(('replay' if '--replay' in args else 'native', kwargs['input']))
        return native_result

    def observe_properties(_binary, stream, _counts):
        jobs.append(('properties', stream))
        return native_result, native_result.stdout

    with ExitStack() as patches, redirect_stdout(io.StringIO()):
        def stub(module, name, impl, *, create=False):
            patches.enter_context(patch.object(module, name, impl, create=create))
        stub(fresh_fuzz, 'generated', lambda *_: candidates)
        stub(fresh_fuzz, 'known_failures', dict)
        stub(sys, 'argv', ['fresh-fuzz', '--out', str(out), 'candidate', 'properties'])
        stub(erase_extent_fixture, 'trace', trace)
        stub(origin_fixture, 'dump', observe_reference)
        stub(oracle, 'Display', Display)
        stub(oracle, 'FrameConflict', FrameConflict, create=True)
        stub(screen, 'dumps', lambda _: 'frame')
        stub(screen, 'loads', lambda _: frame)
        comparisons = []
        stub(screen, 'compare', lambda expected, _actual: comparisons.append(expected) or [])
        for module in (repair_background_fixture, legacy_black_fixture, dch_tail_fixture):
            stub(module, 'repair', lambda data: (data, []))
        stub(report_fixture, 'without_bold', lambda data: (data, []))
        stub(report_fixture, 'tab_operations', lambda _: [])
        stub(chunking_suite, 'events', lambda x, _: x)
        stub(chunking_suite, 'encode', lambda x, _: x)
        stub(corpus_properties, 'encode', lambda x: (x, []))
        stub(corpus_properties, 'observe', observe_properties)
        stub(fresh_fuzz.subprocess, 'run', native_run)
        rc = fresh_fuzz.main()
    result = json.loads((out / 'result.json').read_text())
    assert len(result['cases']) == 9, 'possible exclusions stopped the whole drive'
    assert observations == [(i, 'reference') for i in range(1, 10)]
    assert jobs == [(job, bytes([i])) for i in range(1, 10)
                    for job in ('native', 'replay', 'replay', 'properties')]
    assert set(result['reference_exclusions']) == {f'fresh-{i:04d}' for i in range(1, conflicting + 1)}
    assert result['reference_excluded_cases'] == conflicting
    assert result['reference_candidate_cases'] == 9
    assert len(comparisons) == 2 * (9 - conflicting - 2 * unclassified)
    for seed in range(1, 10):
        case = result['cases'][f'fresh-{seed:04d}']
        assert bool(case['reference_exclusion']) == (seed <= conflicting), case
        expected = ['reference-observation-or-bound'] if unclassified and seed in (8, 9) else []
        assert [failure['name'] for failure in case['failures']] == expected, case
    assert bool(rc) == (conflicting > 5 or unclassified)
    assert result['failed'] == int(conflicting > 5) + 2 * unclassified


def strict_reference_error_types():
    import run as oracle
    import origin_fixture

    # A successful terminal launch can still return inconsistent cell data.
    # The ordinary origin wrapper must not reinterpret that as cursor metadata.
    mismatch = [([ord('A')], '-', 0)]
    with patch.object(oracle, 'run_pass', return_value={}), \
            patch.object(oracle, 'describe', side_effect=lambda _: oracle.lay_out(mismatch, ['FFBE'], 1, row=7)), \
            patch.object(origin_fixture, 'finish_d12', side_effect=AssertionError('not a cursor report')), \
            TemporaryDirectory() as path:
        work = Path(path)
        try:
            origin_fixture.dump(None, work / 'input', 1, 1, work)
        except oracle.FrameConflict as error:
            assert error.row == 7
        else:
            raise AssertionError('inconsistent cell reports accepted')


def main():
    assert profile_settings('pull-request') == (200, 4096)
    assert profile_settings('nightly') == (5000, 4096)
    try:
        profile_settings('unknown')
    except ValueError:
        pass
    else:
        raise AssertionError('unknown profile accepted')
    cases = generated(200, 4096)
    assert len(cases) == 200 and list(cases)[0] == 'fresh-0001' and list(cases)[-1] == 'fresh-0200'
    for seed, (name, data) in enumerate(cases.items(), 1):
        assert name == 'fresh-%04d' % seed and data == fuzz.stream(seed, 4096)
        assert len(data) >= 4096
    assert generated(2, 1024) == generated(2, 1024)
    assert select_cases(cases, None) == cases
    assert list(select_cases(cases, ['fresh-0015', 'fresh-0032'])) == ['fresh-0015', 'fresh-0032']
    for selection in (['fresh-0015', 'fresh-0015'], ['fresh-0201'], ['unknown']):
        try:
            select_cases(cases, selection)
        except ValueError:
            pass
        else:
            raise AssertionError('duplicate or unknown diagnostic selection accepted')
    assert len(generated(5000, 64)) == 5000
    for count, size in ((0, 4096), (5001, 4096), (200, 0), (1, 65537)):
        try:
            generated(count, size)
        except ValueError:
            pass
        else:
            raise AssertionError(('unbounded drive accepted', count, size))
    print('PASS fresh-fuzz generator=owned exact-count=200 minimum-bytes=4096 nightly-count=5000 bounded-refusals')
    with TemporaryDirectory() as path:
        root = Path(path)
        for label, conflicts, unexpected in (('under', 4, False), ('at', 5, False),
                                              ('over', 6, False), ('other-errors', 4, True)):
            try:
                exercise_observation_plan(root / label, conflicts, unclassified=unexpected)
            except (AssertionError, KeyError) as error:
                print(f'FAIL fresh-reference-observed-exclusions {label}: {error}', flush=True)
                return 1
    strict_reference_error_types()
    print('PASS fresh-reference-observed-exclusions possible=9 cap=5 below-at-above wrong-row-and-unrelated-refused all-candidate-checks')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
