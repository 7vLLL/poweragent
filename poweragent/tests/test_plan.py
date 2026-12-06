"""方案编排与设计说明的测试。

关键约定：数字全部来自确定性代码；模型文字单独成段，且要能识别出
「文字里出现、但事实里没有」的数字。
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.llm import ChatResult, LLMConfig, LLMTruncated  # noqa: E402
from poweragent.nlu import Requirement  # noqa: E402
from poweragent.plan import explain_design, make_plan, suspicious_numbers  # noqa: E402


def req(vin_min, vin_max, vout, iout):
    return Requirement(vin_min=vin_min, vin_max=vin_max, vout=vout, iout=iout)


class TestMakePlan(unittest.TestCase):
    def test_buck(self):
        p = make_plan(req(12, 12, 3.3, 2), "T1")
        self.assertTrue(p.ok, p.error)
        self.assertEqual(p.topology, "buck")
        self.assertIn("占空比(理想)", p.metrics)
        self.assertAlmostEqual(p.metrics["分压上臂(Ω)"], 31250, delta=1)
        self.assertEqual(p.spec.project, "T1")

    def test_boost(self):
        p = make_plan(req(3.7, 4.2, 5, 1), "T2")
        self.assertTrue(p.ok, p.error)
        self.assertEqual(p.topology, "boost")
        self.assertEqual(p.spec.project, "T2")

    def test_ldo(self):
        p = make_plan(req(5, 5, 3.3, 0.2), "T3")   # 0.2A 时 LDO 功耗 0.34W ≤ 0.5W
        self.assertTrue(p.ok, p.error)
        self.assertEqual(p.topology, "ldo")

    def test_range_note_recorded(self):
        p = make_plan(req(3.7, 4.2, 5, 1), "T4")
        self.assertTrue(any("上限" in a for a in p.requirement.assumptions))

    def test_buck_boost_unsupported(self):
        p = make_plan(req(3.0, 5.0, 4.0, 0.5), "T5")
        self.assertFalse(p.ok)
        self.assertEqual(p.topology, "buck-boost")
        self.assertIn("未实现", p.error)

    def test_out_of_table_reported_not_crashed(self):
        p = make_plan(req(9, 9, 1.2, 0.1), "T6")
        self.assertFalse(p.ok)
        self.assertIn("档位", p.error)

    def test_over_rating_reported(self):
        p = make_plan(req(30, 30, 3.3, 1), "T7")
        self.assertFalse(p.ok)
        self.assertIn("额定", p.error)


class TestExplain(unittest.TestCase):
    def _plan(self):
        return make_plan(req(12, 12, 3.3, 2), "T8")

    def test_numbers_from_facts_not_flagged(self):
        p = self._plan()
        text = "选 Buck 因为压差大，占空比 0.275，电感 7.97 微亨，注意峰值电流。"
        with mock.patch("poweragent.plan.chat", return_value=ChatResult(text=text)):
            got, stray = explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertEqual(got, text)
        self.assertEqual(stray, [], f"合理引用被误判：{stray}")

    def test_fabricated_numbers_flagged(self):
        p = self._plan()
        text = "这块板子效率能到 99%，成本约 42 元。"
        with mock.patch("poweragent.plan.chat", return_value=ChatResult(text=text)):
            _, stray = explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertIn("99", stray)
        self.assertIn("42", stray)

    def test_retries_with_doubled_budget_when_truncated(self):
        """推理型模型预算不够时按 3000→6000 重试，只在实际截断时多花一次。"""
        p = self._plan()
        first = ChatResult(text="半句", finish_reason="length", reasoning_tokens=2900)
        second = ChatResult(text="完整的一段说明" * 10, finish_reason="stop")
        with mock.patch("poweragent.plan.chat", side_effect=[first, second]) as fake:
            text, _ = explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertTrue(text.startswith("完整"))
        limits = [c.kwargs["max_tokens"] for c in fake.call_args_list]
        self.assertEqual(limits, [3000, 6000])

    def test_retries_when_budget_eaten_by_reasoning(self):
        """正文为空且推理耗尽预算时，应换个更大的预算重试，而不是直接判死。"""
        p = self._plan()
        ok = ChatResult(text="完整的说明" * 12, finish_reason="stop")
        with mock.patch("poweragent.plan.chat",
                        side_effect=[LLMTruncated("推理吃光预算"), ok]) as fake:
            text, _ = explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertTrue(text.startswith("完整"))
        self.assertEqual([c.kwargs["max_tokens"] for c in fake.call_args_list], [3000, 6000])

    def test_gives_up_after_two_truncations(self):
        p = self._plan()
        bad = ChatResult(text="半句", finish_reason="length", reasoning_tokens=5900)
        with mock.patch("poweragent.plan.chat", return_value=bad):
            with self.assertRaises(ValueError) as ctx:
                explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertIn("连续两次", str(ctx.exception))

    def test_truncated_explanation_rejected(self):
        """截断的文字不能当设计说明：必须报错，而不是把半句话写进报告。"""
        p = self._plan()
        with mock.patch("poweragent.plan.chat",
                        return_value=ChatResult(text="因输入最高", finish_reason="length",
                                                reasoning_tokens=1900)):
            with self.assertRaises(ValueError) as ctx:
                explain_design(p, LLMConfig(base_url="http://x/v1", model="m"))
        self.assertIn("截断", str(ctx.exception))

    def test_suspicious_numbers_direct(self):
        facts = {"a": 3.3, "b": "输入 12V"}
        self.assertEqual(suspicious_numbers("输出 3.3 或 12", facts), [])
        self.assertEqual(suspicious_numbers("输出 5.5", facts), ["5.5"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
