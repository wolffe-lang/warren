#!/usr/bin/env python3
"""Keep the compose gate at four times the measured both-host maximum."""
import copy
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


def required_bound(data):
    assert data['schema'] == 1 and data['rounds'] == 12
    assert data['round_cap'] == 67108864 and data['work_cap'] == 8388608
    assert set(data['takes']) == {'aarch64-apple-darwin', 'x86_64-unknown-linux-gnu'}
    maxima = []
    for row in data['takes'].values():
        assert len(row['old']) == len(row['new']) == 3
        assert all(isinstance(value, int) and value > 0 for value in row['old'] + row['new'])
        assert max(row['new']) < min(row['old'])
        maxima.append(max(row['new']))
    maximum = max(maxima)
    bound = ((maximum * 4 + 2 ** 20 - 1) // 2 ** 20) * 2 ** 20
    assert bound < data['previous_gate_bound'], 'a gate ceiling may only go down'
    return bound


def gate_matches(text, bound):
    pattern = (r'^step compose-damage-native python3 -I tools/vt/peak_bound\.py '
               r'--name compose-damage-native --bound (\d+) -- '
               r'"\$root/target/native/measure-child" "\$root/target/native/compose-damage" 12$')
    rows = re.findall(pattern, text, re.M)
    return rows == [str(bound)]


class PeakPolicy(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'tests/vt/compose_lifetime_takes.json').read_text())

    def test_four_times_both_host_maximum_rounded_up_to_mib(self):
        self.assertEqual(required_bound(self.data), 173015040)

    def test_no_missing_host_take_or_increased_ceiling(self):
        for mutation in ('missing-host', 'missing-take', 'increased'):
            bad = copy.deepcopy(self.data)
            if mutation == 'missing-host': bad['takes'].pop('x86_64-unknown-linux-gnu')
            elif mutation == 'missing-take': bad['takes']['aarch64-apple-darwin']['new'].pop()
            else: bad['previous_gate_bound'] = 173015040
            with self.assertRaises(AssertionError): required_bound(bad)

    def test_refuse_old_too_low_or_changed_workload(self):
        line = ('step compose-damage-native python3 -I tools/vt/peak_bound.py --name compose-damage-native '
                '--bound 173015040 -- "$root/target/native/measure-child" "$root/target/native/compose-damage" 12\n')
        self.assertTrue(gate_matches(line, 173015040))
        for wrong in (line.replace('173015040', '3817865216'), line.replace('173015040', '1'),
                      line.replace(' 12\n', ' 1\n'), line + line):
            self.assertFalse(gate_matches(wrong, 173015040))

    def test_actual_gate_matches_measured_policy_and_pin(self):
        # These are the pins of the recorded baseline and repaired takes.
        # Do not relabel them when the compiler changes. The gate below still
        # runs the full workload under the current pin on each host.
        self.assertEqual(self.data['wolf_rev'], '95e4053fc4cb818e18454057bc5557f75d5571c3')
        self.assertEqual(self.data['std_rev'], 'd58f9e1ce3af39b65a1502db21c7e6656b9f2b64')
        self.assertTrue(gate_matches((ROOT / 'tools/gate').read_text(), required_bound(self.data)),
                        'compose gate must use the both-host four-times ceiling without reducing 12 rounds')


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PeakPolicy))
    print('COMPOSE-PEAK-POLICY cases=%d failed=%d errors=%d' % (result.testsRun, len(result.failures), len(result.errors)))
    if not result.wasSuccessful():
        print('FAIL compose-peak-policy-rows')
        raise SystemExit(1)
