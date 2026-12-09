"""制造资料模块的确定性断言。"""

import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent import fab  # noqa: E402
from poweragent.circuits import ldo_3v3, power_board  # noqa: E402


class TestBom(unittest.TestCase):
    def test_same_device_merged(self) -> None:
        spec = power_board("T", 12.0, 5.0, 0.8)
        rows = fab.build_bom(spec)
        # 两颗 10µF 输入/输出电容应合并成一行、数量 2
        caps = [r for r in rows if r.device.startswith("CL21A106")]
        self.assertTrue(caps)
        self.assertGreaterEqual(caps[0].qty, 2)
        self.assertIn(",", caps[0].designator)

    def test_unknown_footprint_marked(self) -> None:
        spec = ldo_3v3("T", 5.0, 3.3, 0.5)
        rows = fab.build_bom(spec)
        unknown = [r for r in rows if r.footprint == "待核对"]
        for r in unknown:
            self.assertIn("需人工核对", r.note)


class TestRules(unittest.TestCase):
    def test_missing_declaration_blocks(self) -> None:
        checks = fab.check_declared({})
        self.assertTrue(all(c["判定"] == "BLOCKED" for c in checks))

    def test_three_tiers(self) -> None:
        checks = fab.check_declared({"line_width": 0.05, "line_spacing": 0.12, "hole_diameter": 0.3})
        by = {c["项"]: c["判定"] for c in checks}
        self.assertEqual(by["最小线宽"], "FAIL")      # 低于极限
        self.assertEqual(by["最小线距"], "WARN")      # 达极限未达建议
        self.assertEqual(by["最小成品孔径"], "PASS")

    def test_thickness_below_limit_fails(self) -> None:
        checks = fab.check_declared({"board_thickness": 0.4})
        self.assertEqual(next(c for c in checks if "板厚" in c["项"])["判定"], "FAIL")


class TestExport(unittest.TestCase):
    def test_manifest_hash_stable(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            spec = ldo_3v3("T", 5.0, 3.3, 0.5)
            res = fab.export(spec, d, {"layers": 2, "thickness": 1.6})
            man = json.load(open(res["manifest"], encoding="utf-8"))
            for item in man["files"]:
                path = os.path.join(d, item["file"])
                digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
                self.assertEqual(item["sha256"], digest)
            self.assertTrue(os.path.isfile(res["bom"]))


if __name__ == "__main__":
    unittest.main()
