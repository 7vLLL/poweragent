"""参数计算与拓扑规则的单元测试。

数值全部为手算核对结果，不是“跑出来是多少就 assert 多少”。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.calc import (  # noqa: E402
    buck_calc, boost_calc, ldo_check, recommend_topology,
)


class TestBuck(unittest.TestCase):
    def test_typical_12v_to_3v3_2a(self):
        """12V→3.3V/2A：D_ideal=0.275，D_act≈0.324，L≈7.97µH，Isat≥2.99A，Cout≈4.55µF。"""
        r = buck_calc(12.0, 3.3, 2.0)
        self.assertAlmostEqual(r.duty_ideal, 3.3 / 12, places=9)
        self.assertAlmostEqual(r.duty, 3.3 / (12 * 0.85), places=6)
        self.assertAlmostEqual(r.delta_il_a, 0.6, places=6)
        # 电感用理想伏秒平衡，不能把含效率的占空比代进来（会重复计入损耗）
        self.assertAlmostEqual(r.inductance_h,
                               (12 - 3.3) * (3.3 / 12) / (500_000 * 0.6), places=12)
        self.assertAlmostEqual(r.inductance_h * 1e6, 7.975, places=3)
        self.assertAlmostEqual(r.peak_current_a, 2.3, places=6)
        self.assertAlmostEqual(r.required_isat_a, 2.99, places=6)
        self.assertAlmostEqual(r.cout_f, 0.6 / (8 * 500_000 * (3.3 * 0.01)), places=12)
        # 反馈分压：Vout=Vref*(1+Rtop/Rbottom)，Rbottom=10k
        self.assertAlmostEqual(r.fb_top_ohm, 10_000 * (3.3 / 0.8 - 1), places=3)

    def test_high_duty_warns(self):
        """5V→4.2V：理想占空比 0.84，含效率后 0.988，接近直通应给出提示。"""
        r = buck_calc(5.0, 4.2, 0.5)
        self.assertAlmostEqual(r.duty_ideal, 0.84, places=9)
        self.assertGreater(r.duty, 0.9)
        self.assertLess(r.duty, 1.0)
        self.assertTrue(any("占空比" in n for n in r.notes))

    def test_duty_over_one_rejected(self):
        """5V→4.5V 含 85% 效率后占空比超过 1，必须拒绝而不是给个假结果。"""
        with self.assertRaises(ValueError):
            buck_calc(5.0, 4.5, 0.5)

    def test_rejects_vin_le_vout(self):
        with self.assertRaises(ValueError):
            buck_calc(3.3, 3.3, 1.0)

    def test_rejects_nonpositive_current(self):
        with self.assertRaises(ValueError):
            buck_calc(12.0, 3.3, 0.0)

    def test_zero_vout_raises_value_error_not_division(self):
        """vout=0 曾经直接除零崩栈，必须是可读的 ValueError。"""
        with self.assertRaises(ValueError):
            buck_calc(12.0, 0.0, 1.0)

    def test_negative_vout_rejected(self):
        """负输出曾算出负电感与负分压电阻而不报错。"""
        with self.assertRaises(ValueError):
            buck_calc(12.0, -1.0, 1.0)

    def test_vout_at_or_below_vref_rejected(self):
        """输出电压不高于反馈基准时，上臂电阻为负，必须拒绝。"""
        with self.assertRaises(ValueError):
            buck_calc(12.0, 0.8, 1.0)

    def test_nan_rejected(self):
        with self.assertRaises(ValueError):
            buck_calc(float("nan"), 3.3, 1.0)

    def test_zero_efficiency_rejected(self):
        with self.assertRaises(ValueError):
            buck_calc(12.0, 3.3, 1.0, eta=0.0)


class TestBoost(unittest.TestCase):
    def test_li_ion_to_5v_1a(self):
        """3.7V→5V/1A：D_ideal=0.26，D_act≈0.371，Iin≈1.59A，L≈4.03µH。"""
        r = boost_calc(3.7, 5.0, 1.0)
        d_ideal = 1 - 3.7 / 5.0
        d_actual = 1 - (3.7 * 0.85 / 5.0)
        self.assertAlmostEqual(r.duty_ideal, d_ideal, places=9)
        self.assertAlmostEqual(r.duty, d_actual, places=6)
        iin = 1.0 * (5.0 / 3.7) / 0.85
        self.assertAlmostEqual(r.delta_il_a, 0.30 * iin, places=6)
        self.assertAlmostEqual(r.inductance_h,
                               3.7 * d_ideal / (500_000 * 0.30 * iin), places=12)
        self.assertAlmostEqual(r.peak_current_a, iin + 0.30 * iin / 2, places=6)
        # 输出电容用理想占空比：Cout = Iout*D_id/(fsw*ΔVout)
        self.assertAlmostEqual(r.cout_f, 1.0 * d_ideal / (500_000 * (5.0 * 0.01)), places=12)

    def test_rejects_vout_le_vin(self):
        with self.assertRaises(ValueError):
            boost_calc(5.0, 5.0, 1.0)


class TestLdo(unittest.TestCase):
    def test_small_drop_is_disciplined(self):
        """3.6V→3.3V/0.1A：P=0.03W，结温 26.8℃，可行。"""
        r = ldo_check(3.6, 3.3, 0.1)
        self.assertAlmostEqual(r.dissipation_w, 0.03, places=6)
        self.assertAlmostEqual(r.tj_est_c, 25 + 0.03 * 60, places=3)
        self.assertTrue(r.feasible)
        self.assertEqual(r.notes, [])

    def test_large_drop_needs_heatsink_note(self):
        r = ldo_check(12.0, 3.3, 0.1)
        self.assertAlmostEqual(r.dissipation_w, 0.87, places=6)
        self.assertTrue(any("散热" in n for n in r.notes))

    def test_over_temperature_infeasible(self):
        r = ldo_check(12.0, 5.0, 0.5, theta_ja=60, ta=50)
        self.assertFalse(r.feasible)

    def test_rejects_vin_le_vout(self):
        with self.assertRaises(ValueError):
            ldo_check(3.3, 3.3, 0.1)

    def test_rejects_negative_current(self):
        """负电流曾算出 -1.7W 功耗并判为「可行」，与开关方案那处缺陷同类。"""
        with self.assertRaises(ValueError):
            ldo_check(5.0, 3.3, -1.0)

    def test_rejects_zero_current(self):
        with self.assertRaises(ValueError):
            ldo_check(5.0, 3.3, 0.0)


class TestTopologyRule(unittest.TestCase):
    def test_small_drop_picks_ldo(self):
        t, why = recommend_topology(3.6, 4.2, 3.3, 0.1)
        self.assertEqual(t, "ldo")
        self.assertIn("0.03W", why.replace(" ", ""))

    def test_big_drop_picks_buck(self):
        t, why = recommend_topology(12.0, 12.0, 3.3, 2.0)
        self.assertEqual(t, "buck")
        self.assertIn("17.4", why)

    def test_input_below_output_picks_boost(self):
        t, _ = recommend_topology(3.0, 4.2, 5.0, 1.0)
        self.assertEqual(t, "boost")

    def test_spanning_input_picks_buck_boost(self):
        t, _ = recommend_topology(3.0, 5.0, 4.0, 0.5)
        self.assertEqual(t, "buck-boost")

    def test_same_input_same_result(self):
        """规则必须确定性：同一输入连续调用结果一致。"""
        a = recommend_topology(5.0, 5.0, 3.3, 0.4)
        b = recommend_topology(5.0, 5.0, 3.3, 0.4)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
