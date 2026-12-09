"""交付编排的断言（不连客户端）。"""

import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent import deliver  # noqa: E402


class TestSections(unittest.TestCase):
    def test_calc_section_has_numbers(self) -> None:
        spec = deliver._spec("board", "T", 12.0)
        text = "\n".join(deliver._calc_section(spec))
        self.assertIn("分压回算电压", text)
        self.assertIn("电感", text)
        self.assertIn("µH", text)

    def test_fab_section_counts_blocked(self) -> None:
        spec = deliver._spec("board", "T", 12.0)
        checks = [{"项": "最小线宽", "值": "0.15", "判定": "PASS", "依据": "-"},
                  {"项": "阻焊桥宽度", "值": "未声明", "判定": "BLOCKED", "依据": "-"}]
        text = "\n".join(deliver._fab_section({"checks": checks}))
        self.assertIn("待确认 1 项", text)
        self.assertIn("阻焊桥宽度", text)

    def test_gen_section_reports_failure(self) -> None:
        text = "\n".join(deliver._gen_section({"ok": False, "hint": "工程名重复"}))
        self.assertIn("生成失败", text)
        self.assertIn("工程名重复", text)


class TestDeliverNoGen(unittest.TestCase):
    def test_produces_four_files(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            res = deliver.deliver("board", "T", d, vin=12.0, do_gen=False,
                                  line_width=0.15, line_spacing=0.15, hole_diameter=0.3)
            for key in ("report", "bom", "note", "manifest"):
                self.assertTrue(os.path.isfile(res[key]), key)
            text = io.open(res["report"], encoding="utf-8").read()
            self.assertIn("参数计算", text)
            self.assertIn("制造资料", text)
            self.assertIn("交付文件", text)
            man = json.load(io.open(res["manifest"], encoding="utf-8"))
            self.assertTrue(man["files"])


if __name__ == "__main__":
    unittest.main()
