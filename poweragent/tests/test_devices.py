"""器件表与电路模板的测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.devices import (DEVICES, by_role, check_pins_against_live,  # noqa: E402
                                check_ratings, get, nearest, pick_divider)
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


class TestSeriesChain(unittest.TestCase):
    """上臂多颗电阻必须是串联链，不能都接在 VOUT 与 FB 之间（那是并联）。"""

    def test_multi_top_resistor_is_series(self):
        s = buck_adj(vin=12, vout=5.86, iout=2)   # 该工况需 63.2k = 31.6k × 2
        nets = {n.name: n.pins for n in s.nets}
        self.assertIn("FBMID1", nets, f"缺少串联中间节点，实际网络：{sorted(nets)}")
        self.assertEqual(set(nets["FBMID1"]), {"R1.2", "R2.1"})
        # 并联的典型特征是第一颗的第二脚也挂在 VOUT 上，或第二颗的第一脚挂在 VOUT 上
        self.assertNotIn("R1.2", nets["VOUT"])
        self.assertNotIn("R2.1", nets["VOUT"])
        self.assertEqual(nets["VOUT"].count("R1.1"), 1)

    def test_series_sum_matches_facts(self):
        s = buck_adj(vin=12, vout=5.86, iout=2)
        tops = [p for p in s.parts if p.des.startswith("R") and p.des != "R3"]
        self.assertEqual(len(tops), 2)
        self.assertEqual(tops[0].device, tops[1].device)
        self.assertAlmostEqual(s.facts.fb_top, 2 * 31_600.0, places=6)
        self.assertLess(abs(s.facts.actual_vout - 5.86), 0.05)


class TestCapBank(unittest.TestCase):
    def test_bank_exceeds_single_cap_when_needed(self):
        """需求超过单颗最大容值时，应并联多颗而不是报错或降级。

        3.7→5V/1.5A 需约 15.6µF，单颗最大 10µF，必须并联两颗。
        """
        s = boost_5v(vin=3.7, vout=5.0, iout=1.5)
        caps = [p for p in s.parts if p.des.startswith("C") and p.des != "C1"]
        self.assertGreaterEqual(len(caps), 2)
        self.assertGreaterEqual(s.facts.cout, 15.6e-6)

    def test_bank_reports_actual_total_not_needed(self):
        s = boost_5v(vin=3.7, vout=5.0, iout=1)
        caps = [p for p in s.parts if p.des.startswith("C") and p.des != "C1"]
        self.assertAlmostEqual(s.facts.cout, 10e-6 * len(caps), places=12)

    def test_bank_too_large_rejected(self):
        """并联颗数超上限时明确拒绝，而不是铺 100 颗电容。"""
        from poweragent.circuits import MAX_CAP_BANK, _cap_bank
        with self.assertRaises(ValueError):
            _cap_bank("C", 2, 10e-6 * (MAX_CAP_BANK + 2), 700, 500)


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
        self.assertEqual(l1.device, "SWPA6045S100MT")   # 10µH ≥ 计算 7.97µH

    def test_output_cap_bank_enough(self):
        """Boost 输出需 14.8µF，单颗 10µF 不够，应并联两颗。"""
        s = boost_5v(vin=3.7, vout=5, iout=1)
        caps = [p for p in s.parts if p.des.startswith("C") and p.des != "C1"]
        self.assertGreaterEqual(len(caps), 2)


class TestNearestAtLeast(unittest.TestCase):
    def test_picks_smallest_not_below_target(self):
        e = nearest("ind", 5.76e-6, at_least=True)
        self.assertGreaterEqual(e.value, 5.76e-6)

    def test_raises_when_none_big_enough(self):
        """目标 100µH 而最大只有 10µH 时必须报错。

        早期版本返回最大档位，等于静默降级 10 倍——容值/感值差一个数量级却生成成功，
        比报错危险得多。
        """
        with self.assertRaises(ValueError) as ctx:
            nearest("ind", 100e-6, at_least=True)
        self.assertIn("没有不小于", str(ctx.exception))

    def test_raises_on_zero_or_negative_target(self):
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                nearest("cap", bad)


class TestPickDivider(unittest.TestCase):
    def test_3v3_uses_31k6(self):
        e, n, act, real, err = pick_divider(3.3, 0.8)
        self.assertEqual(e.device, "RC0603FR-0731K6L")
        self.assertEqual(n, 1)
        self.assertLess(err, 0.02)

    def test_rejects_when_error_too_large(self):
        with self.assertRaises(ValueError):
            pick_divider(12.0, 0.6)

    def test_rejects_vout_not_above_vref(self):
        for bad in (0.8, 0.5):
            with self.assertRaises(ValueError):
                pick_divider(bad, 0.8)

    def test_rejects_nonpositive_bottom(self):
        with self.assertRaises(ValueError):
            pick_divider(3.3, 0.8, r_bottom=0.0)

    def test_returns_series_count_and_sum(self):
        """返回的「实际阻值」必须是颗数 × 单颗值，调用方据此串联合成。"""
        e, n, act, real, err = pick_divider(5.86, 0.8)
        self.assertEqual(n, 2)
        self.assertAlmostEqual(act, e.value * n, places=6)
        self.assertAlmostEqual(real, 0.8 * (1 + act / 10_000), places=9)


class TestSpecInternalConsistency(unittest.TestCase):
    """不依赖客户端的一致性检查：放置的实物必须与 facts 声称的一致。

    这组用例正是为了自动发现「上臂电阻被接成并联」那类错误——
    选型函数说「上臂 63.2k」，电路实物却只有 31.6k，两者一比对就露馅。
    """

    VALUE = None

    def setUp(self):
        type(self).VALUE = {d.device: d.value for d in DEVICES.values() if d.value}

    def _resistors(self, spec):
        return [p for p in spec.parts if p.des.startswith("R")]

    def _check_divider(self, spec, vref):
        rs = self._resistors(spec)
        self.assertGreaterEqual(len(rs), 2)
        *tops, bottom = rs
        total_top = sum(self.VALUE[r.device] for r in tops)
        bot = self.VALUE[bottom.device]
        self.assertAlmostEqual(spec.facts.fb_top, total_top, places=6,
                               msg="facts 的上臂阻值与实际放置的电阻之和不符")
        self.assertAlmostEqual(spec.facts.fb_bottom, bot, places=6)
        self.assertAlmostEqual(spec.facts.actual_vout, vref * (1 + total_top / bot), places=6)
        self.assertLess(abs(spec.facts.actual_vout / spec.facts.target_vout - 1), 0.05)

    def test_buck_divider_matches_placed_parts(self):
        for vout in (1.2, 1.8, 2.4, 3.2, 3.3, 5.0, 5.86, 8.0):
            try:
                spec = buck_adj(vin=12, vout=vout, iout=1)
            except ValueError:
                continue          # 表内无合适档位，明确拒绝也是正确行为
            with self.subTest(vout=vout):
                self._check_divider(spec, 0.8)

    def test_boost_divider_matches_placed_parts(self):
        for vout in (3.3, 5.0, 6.0, 9.0):
            try:
                spec = boost_5v(vin=3.7, vout=vout, iout=0.5)
            except ValueError:
                continue
            with self.subTest(vout=vout):
                self._check_divider(spec, 0.6)

    def test_series_chain_links_every_top_resistor(self):
        """每颗上臂电阻的两个脚都必须在网络里出现，且中间节点成对相连。"""
        spec = buck_adj(vin=12, vout=3.2, iout=2)     # 该工况 = 10k × 3 串联
        rs = self._resistors(spec)
        tops = rs[:-1]
        self.assertEqual(len(tops), 3)
        nets = {n.name: n.pins for n in spec.nets}
        for i in range(1, len(tops)):
            self.assertIn(f"FBMID{i}", nets)
            self.assertEqual(set(nets[f"FBMID{i}"]), {f"R{i}.2", f"R{i + 1}.1"})

    def test_no_part_is_left_floating(self):
        """每个器件的每个引脚都要出现在某个网络里（NC 白名单除外）。

        早期 boost 模板里放过一颗从未连线的 C3，外观正常、DRC 也没报，
        白白多一颗器件；这条用例专门拦这种情况。
        """
        for spec in (ldo_3v3(), buck_adj(), boost_5v()):
            used: dict[str, set] = {}
            for net in spec.nets:
                for pin in net.pins:
                    des, _, num = pin.partition(".")
                    used.setdefault(des, set()).add(num)
            allowed = set(spec.allow_float)
            for part in spec.parts:
                entry = next((d for d in DEVICES.values() if d.device == part.device), None)
                if entry is None or not entry.pins:
                    continue
                dirty = used.get(part.des, set())
                for name, num in entry.pins.items():
                    if f"{part.des}.{name}" in allowed:
                        continue
                    # 连接表里 IC 用功能名、无源器件用引脚号，两种写法都要认
                    self.assertTrue(name in dirty or str(num) in dirty,
                                    f"{part.des} 的引脚 {name}({num}) 未连接")


class TestOutOfTableRejection(unittest.TestCase):
    """表内没有合适档位时必须明确拒绝，并说明缺什么。"""

    def test_buck_inductor_out_of_range(self):
        """9V→1.2V/0.1A 需约 69µH，表内最大 22µH，必须拒绝。"""
        with self.assertRaises(ValueError) as ctx:
            buck_adj(vin=9, vout=1.2, iout=0.1)
        self.assertIn("没有不小于", str(ctx.exception))

    def test_ldo_fixed_output_only(self):
        with self.assertRaises(ValueError):
            ldo_3v3(vin=5.0, vout=5.0, iout=0.1)


class TestDeviceRatings(unittest.TestCase):
    """主控芯片的额定值必须参与判断。

    这些参数一直存在器件表里却没被使用，导致 30V 输入、4A 输出也能生成成功，
    报告显示「DRC 0 违例」——超规格不会报错，实物却会烧。
    """

    def test_buck_vin_below_min(self):
        problems = check_ratings(get("buck_3a"), 4.0, 1.0)
        self.assertTrue(problems)
        self.assertIn("4.5V~28V", problems[0])

    def test_buck_vin_above_max(self):
        self.assertTrue(check_ratings(get("buck_3a"), 30.0, 1.0))

    def test_buck_iout_above_max(self):
        problems = check_ratings(get("buck_3a"), 12.0, 4.0)
        self.assertTrue(problems)
        self.assertIn("3A", problems[0])

    def test_ldo_iout_above_max(self):
        problems = check_ratings(get("ldo_3v3_1a"), 3.6, 1.5)
        self.assertTrue(problems)
        self.assertIn("1A", problems[0])

    def test_ldo_vin_above_abs_max(self):
        self.assertTrue(check_ratings(get("ldo_3v3_1a"), 20.0, 0.5))

    def test_ldo_single_value_is_not_exact_requirement(self):
        """工作电压 15V 是上限，不是「必须正好 15V」。"""
        self.assertEqual(check_ratings(get("ldo_3v3_1a"), 5.0, 0.5), [])

    def test_boost_range_enforced(self):
        self.assertTrue(check_ratings(get("boost_mt3608"), 2.0, 1.0))
        self.assertTrue(check_ratings(get("boost_mt3608"), 30.0, 1.0))

    def test_unknown_rating_skipped(self):
        """输出电流为 `-` 时不臆造额定值。"""
        self.assertEqual(check_ratings(get("boost_mt3608"), 5.0, 1.0), [])

    def test_normal_operating_points_pass(self):
        self.assertEqual(check_ratings(get("buck_3a"), 12.0, 2.0), [])
        self.assertEqual(check_ratings(get("ldo_3v3_1a"), 5.0, 0.5), [])

    def test_templates_reject_out_of_spec(self):
        with self.assertRaises(ValueError) as ctx:
            ldo_3v3(vin=3.6, vout=3.3, iout=1.5)
        self.assertIn("额定", str(ctx.exception))

        with self.assertRaises(ValueError):
            buck_adj(vin=30, vout=3.3, iout=1)

        with self.assertRaises(ValueError):
            buck_adj(vin=12, vout=3.3, iout=4)

        with self.assertRaises(ValueError):
            boost_5v(vin=2.0, vout=5.0, iout=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
