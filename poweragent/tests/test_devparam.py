"""器件参数解析的单元测试，样本取自 JLCEDA Pro 4.1.78 的实测返回。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.devparam import (  # noqa: E402
    parse_description, parse_quantity, parse_range, get_param, get_quantity,
)

# 三条真实返回，未做任何改写
REAL_LDO = ("输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1A;"
            "电源纹波抑制比(PSRR):72dB@(120Hz);输出类型:固定;")
REAL_LDO_2 = ("输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1.2A;"
              "电源纹波抑制比(PSRR):-;输出类型:固定;")
REAL_CAP = "容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;"


class TestParseDescription(unittest.TestCase):
    def test_ldo_fields(self):
        p = parse_description(REAL_LDO)
        self.assertEqual(p["输出电压"], "3.3V")
        self.assertEqual(p["输出电流"], "1A")
        self.assertEqual(p["工作电压"], "15V")
        self.assertEqual(p["输出类型"], "固定")

    def test_key_with_parentheses(self):
        p = parse_description(REAL_LDO)
        self.assertIn("电源纹波抑制比(PSRR)", p)

    def test_cap_fields(self):
        p = parse_description(REAL_CAP)
        self.assertEqual(p["容值"], "100nF")
        self.assertEqual(p["额定电压"], "50V")
        self.assertEqual(p["温度系数"], "X7R")

    def test_empty_and_malformed(self):
        self.assertEqual(parse_description(""), {})
        self.assertEqual(parse_description("没有冒号的一段;"), {})


class TestParseQuantity(unittest.TestCase):
    def test_voltage(self):
        self.assertEqual(parse_quantity("3.3V"), (3.3, "V"))

    def test_current(self):
        self.assertEqual(parse_quantity("1.2A"), (1.2, "A"))

    def test_nano_farad(self):
        val, unit = parse_quantity("100nF")
        self.assertEqual(unit, "F")
        self.assertAlmostEqual(val, 100e-9, places=15)

    def test_micro_henry(self):
        val, unit = parse_quantity("4.7uH")
        self.assertEqual(unit, "H")
        self.assertAlmostEqual(val, 4.7e-6, places=15)

    def test_plain_number(self):
        self.assertEqual(parse_quantity("10"), (10.0, ""))

    def test_unparsable(self):
        self.assertIsNone(parse_quantity("固定"))
        self.assertIsNone(parse_quantity(""))


class TestGetQuantity(unittest.TestCase):
    def test_reads_real_ldo(self):
        p = parse_description(REAL_LDO)
        self.assertEqual(get_quantity(p, "输出电压"), (3.3, "V"))
        self.assertEqual(get_quantity(p, "输出电流"), (1.0, "A"))

    def test_dash_placeholder_returns_none(self):
        p = parse_description(REAL_LDO_2)
        self.assertIsNone(get_quantity(p, "电源纹波抑制比(PSRR)"))

    def test_missing_key_returns_none(self):
        p = parse_description(REAL_CAP)
        self.assertIsNone(get_quantity(p, "输出电流"))

    def test_get_param_fallback_order(self):
        p = {"额定电压": "50V"}
        self.assertEqual(get_param(p, "工作电压", "额定电压"), "50V")
        self.assertEqual(get_param(p, "不存在"), "")


class TestParseRange(unittest.TestCase):
    """额定电压范围解析。实测数据里两种写法都有：区间与单值上限。"""

    def test_halfwidth_tilde(self):
        self.assertEqual(parse_range("4.5V~28V"), (4.5, 28.0))

    def test_fullwidth_tilde(self):
        self.assertEqual(parse_range("2.5V～24V"), (2.5, 24.0))

    def test_single_value_is_max(self):
        self.assertEqual(parse_range("15V"), (15.0, 15.0))

    def test_placeholder_returns_none(self):
        """MT3608 的输出电流就是 `-`，表示未给出，不能编一个额定值。"""
        self.assertIsNone(parse_range("-"))

    def test_garbage_returns_none(self):
        self.assertIsNone(parse_range("abc"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
