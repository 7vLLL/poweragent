"""频率扫描的确定性断言：同一输入必须给出同一张表，且趋势正确。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.circuits import sweep_buck  # noqa: E402


class TestFswSweep(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = sweep_buck(12.0, 5.0, 2.0)

    def test_each_frequency_once_and_sorted(self) -> None:
        fsws = [r["fsw_khz"] for r in self.rows]
        self.assertEqual(len(fsws), len(set(fsws)))
        self.assertEqual(fsws, sorted(fsws))

    def test_required_inductance_falls_with_frequency(self) -> None:
        req = [r["l_req_uh"] for r in self.rows]
        for a, b in zip(req, req[1:]):
            self.assertLess(b, a)

    def test_picked_part_covers_requirement(self) -> None:
        for r in self.rows:
            self.assertGreaterEqual(r["l_pick_uh"] + 1e-9, r["l_req_uh"])

    def test_500k_picks_standard_parts(self) -> None:
        row = next(r for r in self.rows if abs(r["fsw_khz"] - 500) < 1e-6)
        self.assertAlmostEqual(row["l_pick_uh"], 10.0, places=6)
        self.assertAlmostEqual(row["cout_pick_uf"], 4.7, places=6)

    def test_duty_independent_of_frequency(self) -> None:
        self.assertEqual(len({round(r["duty"], 6) for r in self.rows}), 1)


if __name__ == "__main__":
    unittest.main()
