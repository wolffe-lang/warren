#!/usr/bin/env python3
"""Allocation-row controller boundaries; no compiler or child is launched."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('allocation_controller', ROOT / 'tests/vt/allocation_rows.py')
ROWS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ROWS)


class AllocationController(unittest.TestCase):
    def test_positive_requires_actual_named_pass_and_zero(self):
        ROWS.check_observation(0, 'PASS pane-slot-input-reserved detail\n', 'pane-slot-input-reserved')
        for code, text in [(1, 'PASS pane-slot-input-reserved\n'), (0, 'PASS other\n'),
                           (0, 'PASS pane-slot-input-reserved\nFAIL extra bad\n'),
                           (0, 'SKIP pane-slot-input-reserved\n')]:
            with self.assertRaises(ValueError): ROWS.check_observation(code, text, 'pane-slot-input-reserved')

    def test_negative_requires_exact_named_rejection_not_any_failure(self):
        ROWS.check_observation(1, 'FAIL pane-slot-single-owner actual greater\n', 'pane-slot-single-owner', negative=True)
        for code, text in [(0, 'FAIL pane-slot-single-owner\n'), (2, 'FAIL pane-slot-single-owner\n'),
                           (1, 'FAIL compiler-error\n'),
                           (1, 'FAIL pane-slot-single-owner\nFAIL unrelated\n')]:
            with self.assertRaises(ValueError): ROWS.check_observation(code, text, 'pane-slot-single-owner', negative=True)

    def test_default_gate_executes_the_controller_and_its_real_programs(self):
        text = (ROOT / 'tools/gate').read_text()
        self.assertEqual(text.count('step allocation-rows python3 -I tests/vt/allocation_rows.py '), 1)
        for required in ('step pane-slot-probe-build ', 'step compose-lifetime-probe-build ',
                         '--slot "$root/target/native/pane-slot-probe"',
                         '--life "$root/target/native/compose-lifetime-probe"',
                         '--compose "$root/target/native/compose-damage"',
                         '--measure "$root/target/native/measure-child"'):
            self.assertIn(required, text)

    def observations(self, broken=False):
        rows = []
        for style, slope in [('plain', 200 if broken else 100), ('take', 100), ('copy', 200)]:
            for count in (0, 1, 2, 8, 16, 32):
                for repeat in range(3):
                    rows.append(dict(style=style, panes=count, take=repeat, peak=10000 + slope * count,
                                     child_floor=100, parent_floor=1000))
        return rows

    def test_rss_relation_uses_same_host_transfer_and_forced_copy_controls(self):
        ROWS.rss_relation(self.observations())
        with self.assertRaises(ValueError): ROWS.rss_relation(self.observations(broken=True))
        rows = self.observations(); rows.pop()
        with self.assertRaises(ValueError): ROWS.rss_relation(rows)
        rows = self.observations(); rows[0]['child_floor'] = rows[0]['peak']
        with self.assertRaises(ValueError): ROWS.rss_relation(rows)


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(AllocationController))
    print('ALLOCATION-CONTROLLER cases=%d failed=%d errors=%d real-process=NOT-RUN' %
          (result.testsRun, len(result.failures), len(result.errors)))
    raise SystemExit(not result.wasSuccessful())
