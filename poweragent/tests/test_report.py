"""报告渲染测试：结构完整、数字来自代码、模型文字可辨识。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.nlu import Requirement  # noqa: E402
from poweragent.plan import make_plan  # noqa: E402
from poweragent.report import render  # noqa: E402


class TestReport(unittest.TestCase):
    def _plan(self):
        return make_plan(Requirement(12, 12, 3.3, 2), "Rep1")

    def test_sections_present(self):
        md = render(self._plan(), "输入12V 输出3.3V 2A")
        # 只校验标题文字，不绑定编号：没有模型说明时不应出现空号
        for title in ("需求解析", "拓扑判断", "关键参数", "物料清单",
                      "生成前自检", "限制声明"):
            self.assertIn(title, md)
        self.assertNotIn("## 8.", md)
        self.assertIn("## 7. 限制声明", md)

    def test_bom_lists_every_part(self):
        plan = self._plan()
        md = render(plan, "")
        for part in plan.spec.parts:
            self.assertIn(f"| {part.des} | {part.device} |", md)

    def test_numbers_come_from_metrics(self):
        md = render(self._plan(), "")
        self.assertIn("31250", md, "分压上臂应出现在报告中")

    def test_limits_always_stated(self):
        md = render(self._plan(), "")
        self.assertIn("未校验应力裕量", md)

    def test_no_model_section_without_explanation(self):
        md = render(self._plan(), "")
        self.assertNotIn("设计说明（模型生成）", md)

    def test_model_section_and_stray_warning(self):
        md = render(self._plan(), "", "效率很高。", ["99"])
        self.assertIn("设计说明（模型生成）", md)
        self.assertIn("不在计算结果中", md)
        self.assertIn("99", md)

    def test_failed_plan_reports_error(self):
        plan = make_plan(Requirement(9, 9, 1.2, 0.1), "Rep2")
        md = render(plan, "")
        self.assertIn("未生成电路", md)
        self.assertIn("档位", md)
        self.assertIn("限制声明", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
