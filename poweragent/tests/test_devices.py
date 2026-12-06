"""器件表与电路模板的测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.devices import (DEVICES, by_role, check_pins_against_live, get,  # noqa: E402
                                nearest, pick_divider)
from poweragent.circuits import boost_5v, buck_adj, ldo_3v3  # noqa: E402
from poweragent.builder import filter_drc, resolve_allow_float  # noqa: E402


class TestDeviceTable(unittest.TestCase):
    def test_all_entries_have_required_fields(self):
        for k, d in DEVICES.items():
            self.assertEqual(k, d.key)
            self.assertTrue(d.device, f"{k} 缺器件名")
            self.assertIn(d.role, {"buck_ic", "boost_ic", "ldo", "cap", "ind", "res", "diode"})

    def test_unknown_key_raises_with_hint(self):
        with self.assertRaises(KeyError) as ctx:
            get("no_such_device")
        self.assertIn("器件表中没有", str(ctx.exception))

    def test_by_role(self):
        self.assertTrue(by_role("buck_ic"))
        self.assertTrue(by_role("boost_ic"))
        self.assertEqual(by_role("nope"), [])

    def test_power_ics_have_params(self):
        """主控器件必须有参数，否则无法做电气裕量校验。"""
        for role in ("buck_ic", "boost_ic", "ldo"):
            for d in by_role(role):
                self.assertIsNotNone(d.params, f"{d.key} 缺参数")

    def test_pin_check_matches(self):
        d = get("buck_3a")
        live = {"GND": "1", "SW": "2", "VIN": "3", "FB": "4", "EN": "5", "BOOT": "6"}
        self.assertEqual(check_pins_against_live(d, live), [])

    def test_pin_check_accepts_multi_pin_same_name(self):
        """同名多引脚按集合比对：AMS1117 的 VOUT 同时是 2 脚与 4 脚。"""
        d = get("ldo_3v3_1a")
        live = {"GND": {"1"}, "VOUT": {"2", "4"}, "VIN": {"3"}}
        self.assertEqual(check_pins_against_live(d, live), [])

    def test_pin_check_detects_wrong_number_in_set(self):
        d = get("ldo_3v3_1a")
        live = {"GND": {"1"}, "VOUT": {"4"}, "VIN": {"3"}}
        problems = check_pins_against_live(d, live)
        self.assertTrue(problems)
        self.assertIn("VOUT", problems[0])

    def test_pin_check_detects_drift(self):
        """器件库更新导致引脚变化时，必须报出来而不是画错板。"""
        d = get("buck_3a")
        live = {"GND": "1", "SW": "2", "VIN": "9", "FB": "4", "EN": "5", "BOOT": "6"}
        problems = check_pins_against_live(d, live)
        self.assertTrue(problems)
        self.assertIn("VIN", problems[0])


class TestCircuits(unittest.TestCase):
    def test_ldo_spec(self):
        s = ldo_3v3()
        self.assertEqual(len(s.parts), 3)
        self.assertEqual(len(s.nets), 3)
        self.assertEqual(s.validate(), [])

    def test_buck_spec(self):
        s = buck_adj()
        self.assertEqual(len(s.parts), 7)
        self.assertEqual(len(s.nets), 6)
        self.assertEqual(s.validate(), [])
        names = {n.name for n in s.nets}
        self.assertEqual(names, {"VIN", "SW", "BOOT", "VOUT", "FB", "GND"})

    def test_boost_spec(self):
        s = boost_5v()
        # 输出电容需 14.8µF，用两颗 10µF 并联，故器件数为 8
        self.assertEqual(len(s.parts), 8)
        self.assertEqual(len(s.nets), 5)
        self.assertEqual(s.validate(), [])
        self.assertEqual(s.allow_float, ["U1.NC"])

    def test_controller_pins_use_function_names(self):
        """主控芯片按功能名连接（换同功能芯片不必改表）。

        无源器件（电容、电阻、电感）只有两脚，按引脚号连接更直接，属有意为之。
        """
        s = buck_adj()
        ctrl = [p for n in s.nets for p in n.pins if p.startswith("U1.")]
        self.assertTrue(ctrl)
        self.assertTrue(all(not p.split(".", 1)[1].isdigit() for p in ctrl),
                        f"主控引脚应使用功能名，实际出现：{ctrl}")


class TestAllowFloat(unittest.TestCase):
    def test_resolve_name_to_number(self):
        pins = {"U1.6": {"num": "6", "name": "NC"}, "U1.NC": {"num": "6", "name": "NC"}}
        self.assertEqual(resolve_allow_float(["U1.NC"], pins), {"U1.6"})

    def test_unknown_name_kept_as_is(self):
        self.assertEqual(resolve_allow_float(["U1.9"], {}), {"U1.9"})

    def test_filters_intended_float_only(self):
        raw = [{"type": "warn", "rule": "CHECKFLOATPIN",
                "primitives": [{"designator": "U1", "name": "6"}]},
               {"type": "warn", "rule": "CHECKFLOATPIN",
                "primitives": [{"designator": "U1", "name": "4"}]}]
        pins = {"U1.NC": {"num": "6", "name": "NC"}}
        out = filter_drc(raw, ["U1.NC"], pins)
        self.assertEqual(len(out), 1)
        self.assertIn("U1.4", out[0])


class TestCircuitDeviceConsistency(unittest.TestCase):
    """连接表写的引脚名必须在器件表里存在，否则运行时查不到、线画不出来。"""

    def _check(self, spec, ctrl_key):
        entry = get(ctrl_key)
        names = set(entry.pins or {})
        for net in spec.nets:
            for pin in net.pins:
                des, fn = pin.split(".", 1)
                if des == "U1" and fn.isdigit() is False:
                    self.assertIn(fn, names,
                                  f"{entry.device} 没有名为 {fn} 的引脚（网络 {net.name}）")

    def test_ldo(self):
        self._check(ldo_3v3(), "ldo_3v3_1a")

    def test_buck(self):
        self._check(buck_adj(), "buck_3a")

    def test_boost(self):
        self._check(boost_5v(), "boost_mt3608")


class TestParamDrivenSelection(unittest.TestCase):
    """器件必须由参数计算结果决定，而不是写死。"""

    def test_buck_divider_matches_target(self):
        """目标 3.3V、Vref 0.8V → 上臂应约 31.6k，实际输出接近 3.3V。"""
        s = buck_adj(vin=12, vout=3.3, iout=2)
        r1 = next(p for p in s.parts if p.des == "R1")
        self.assertEqual(r1.device, "RC0603FR-0731K6L")
        self.assertLess(abs(s.facts.actual_vout - 3.3), 0.1)

    def test_boost_divider_matches_target(self):
        """目标 5V、Vref 0.6V → 上臂应约 75k。"""
        s = boost_5v(vin=3.7, vout=5, iout=1)
        r1 = next(p for p in s.parts if p.des == "R1")
        self.assertEqual(r1.device, "CRCW060375K0FKEA")
        self.assertLess(abs(s.facts.actual_vout - 5.0), 0.2)

    def test_unsupported_vout_rejected(self):
        """器件表凑不出目标电压时必须拒绝，而不是给一个偏很多的电路。"""
        with self.assertRaises(ValueError):
            boost_5v(vin=3.7, vout=12, iout=0.5)

    def test_inductor_never_below_required(self):
        """电感宁大不小：感值偏小会让纹波超标。"""
        s = buck_adj(vin=12, vout=3.3, iout=2)
        l1 = next(p for p in s.parts if p.des == "L1")
        self.assertEqual(l1.device, "SWPA6045S100MT")   # 10µH ≥ 计算 9.38µH

    def test_output_cap_bank_enough(self):
        """Boost 输出需 14.8µF，单颗 10µF 不够，应并联两颗。"""
        s = boost_5v(vin=3.7, vout=5, iout=1)
        caps = [p for p in s.parts if p.des.startswith("C") and p.des != "C1"]
        self.assertGreaterEqual(len(caps), 2)


class TestNearestAtLeast(unittest.TestCase):
    def test_picks_smallest_not_below_target(self):
        e = nearest("ind", 5.76e-6, at_least=True)
        self.assertGreaterEqual(e.value, 5.76e-6)

    def test_falls_back_to_largest_when_none_big_enough(self):
        e = nearest("ind", 100e-6, at_least=True)
        self.assertEqual(e.value, max(d.value for d in DEVICES.values()
                                      if d.role == "ind" and d.value))


class TestPickDivider(unittest.TestCase):
    def test_3v3_uses_31k6(self):
        e, n, act, real, err = pick_divider(3.3, 0.8)
        self.assertEqual(e.device, "RC0603FR-0731K6L")
        self.assertEqual(n, 1)
        self.assertLess(err, 0.02)

    def test_rejects_when_error_too_large(self):
        with self.assertRaises(ValueError):
            pick_divider(12.0, 0.6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
