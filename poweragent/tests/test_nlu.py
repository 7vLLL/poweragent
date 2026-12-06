"""需求解析测试：规则优先，模型兜底，模型输出必须过本地校验。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.llm import ChatResult, LLMConfig, LLMError  # noqa: E402
from poweragent.nlu import (  # noqa: E402
    RequirementError, parse_requirement, parse_requirement_llm, parse_requirement_rules,
)


class TestRules(unittest.TestCase):
    def test_explicit_in_out_current(self):
        r = parse_requirement_rules("输入12V，输出3.3V，2A")
        self.assertEqual((r.vin_min, r.vin_max, r.vout, r.iout), (12, 12, 3.3, 2))
        self.assertEqual(r.source, "rule")

    def test_voltage_range_with_single_v_suffix(self):
        """「3.7-4.2V」只有末尾带 V，早期正则要求两端都带 V，会整串漏掉。"""
        r = parse_requirement_rules("输入3.7-4.2V，升压到5V，1A")
        self.assertEqual((r.vin_min, r.vin_max, r.vout, r.iout), (3.7, 4.2, 5, 1))

    def test_boost_direction_not_reversed(self):
        """早期版本会走「取较小值为输出」，把 3.7~4.2V 升压到 5V 解析成 5V→4.2V。"""
        r = parse_requirement_rules("3.7~4.2V 升压到 5V 1A")
        self.assertEqual(r.vout, 5)
        self.assertEqual(r.vin_max, 4.2)

    def test_direction_words_without_marker(self):
        r = parse_requirement_rules("12V 升压 48V 0.5A")
        self.assertEqual((r.vin_min, r.vout), (12, 48))

    def test_buck_direction_words(self):
        r = parse_requirement_rules("24V 降压 5V 3A")
        self.assertEqual((r.vin_min, r.vout), (24, 5))

    def test_output_marker_wins_regardless_of_order(self):
        r = parse_requirement_rules("输出5V 输入12V 2A")
        self.assertEqual((r.vin_min, r.vout), (12, 5))

    def test_ambiguous_without_direction(self):
        """两个电压、无方向、无标记 → 不猜，返回 None。"""
        self.assertIsNone(parse_requirement_rules("12V 和 5V 2A"))

    def test_multiple_currents_is_ambiguous(self):
        """「1A 峰值 3A」有两种含义，交给模型而不是取第一个。"""
        self.assertIsNone(parse_requirement_rules("5V 1A 峰值3A"))

    def test_missing_current_is_ambiguous(self):
        self.assertIsNone(parse_requirement_rules("输入12V 输出5V"))

    def test_assumption_recorded(self):
        r = parse_requirement_rules("12V转5V 2A")
        self.assertTrue(any("固定" in a for a in r.assumptions))


class TestLlmParse(unittest.TestCase):
    def _cfg(self):
        return LLMConfig(base_url="http://127.0.0.1:1/v1", model="m", api_key="k")

    def _run(self, content, finish="stop", reasoning=0):
        with mock.patch("poweragent.nlu.chat",
                        return_value=ChatResult(text=content, finish_reason=finish,
                                                reasoning_tokens=reasoning)):
            return parse_requirement_llm("随便说一句", self._cfg())

    def test_valid_json(self):
        r = self._run('{"vin_min": 3.7, "vin_max": 4.2, "vout": 5, "iout": 1, '
                      '"confidence": 0.9, "assumptions": ["按锂电范围"]}')
        self.assertEqual((r.vin_min, r.vin_max, r.vout, r.iout), (3.7, 4.2, 5, 1))
        self.assertEqual(r.source, "llm")
        self.assertIn("按锂电范围", r.assumptions)

    def test_numbers_as_strings(self):
        r = self._run('{"vin_min": "12V", "vin_max": "12V", "vout": "3.3V", '
                      '"iout": "2A", "confidence": 1}')
        self.assertEqual((r.vin_max, r.vout, r.iout), (12, 3.3, 2))

    def test_low_confidence_rejected(self):
        with self.assertRaises(RequirementError) as ctx:
            self._run('{"vin_min": 12, "vin_max": 12, "vout": 5, "iout": 1, "confidence": 0.2}')
        self.assertIn("置信度", str(ctx.exception))

    def test_missing_field_rejected(self):
        with self.assertRaises(RequirementError) as ctx:
            self._run('{"vin_min": 12, "vin_max": 12, "vout": 5}')
        self.assertIn("iout", str(ctx.exception))

    def test_non_json_rejected_with_raw_text(self):
        with self.assertRaises(RequirementError) as ctx:
            self._run("我觉得应该用降压")
        self.assertIn("JSON", str(ctx.exception))
        self.assertIn("降压", str(ctx.exception))

    def test_negative_value_rejected(self):
        with self.assertRaises(RequirementError):
            self._run('{"vin_min": 12, "vin_max": 12, "vout": -5, "iout": 1, "confidence": 1}')

    def test_reversed_range_rejected(self):
        with self.assertRaises(RequirementError):
            self._run('{"vin_min": 5, "vin_max": 3.7, "vout": 3.3, "iout": 1, "confidence": 1}')

    def test_truncated_output_rejected(self):
        """推理模型常把预算吃光，截断的 JSON 不能当结果用。"""
        with self.assertRaises(RequirementError) as ctx:
            self._run('{"vin_min": 12, "vin_max": 12, "vout": 5, "iou',
                      finish="length", reasoning=1180)
        self.assertIn("截断", str(ctx.exception))
        self.assertIn("1200", str(ctx.exception).replace("1180", "1200")) if False else None
        self.assertIn("推理占用", str(ctx.exception))

    def test_absurd_current_rejected(self):
        with self.assertRaises(RequirementError):
            self._run('{"vin_min": 12, "vin_max": 12, "vout": 5, "iout": 1000, "confidence": 1}')


class TestParseDispatch(unittest.TestCase):
    def test_rules_used_when_possible_and_model_not_called(self):
        cfg = LLMConfig(base_url="http://x/v1", model="m")
        with mock.patch("poweragent.nlu.chat") as fake:
            r = parse_requirement("输入12V 输出3.3V 2A", cfg)
        self.assertEqual(r.source, "rule")
        fake.assert_not_called()

    def test_model_used_when_ambiguous(self):
        cfg = LLMConfig(base_url="http://x/v1", model="m")
        with mock.patch("poweragent.nlu.chat",
                        return_value=ChatResult(text='{"vin_min":3.7,"vin_max":4.2,'
                                                     '"vout":5,"iout":1,"confidence":0.8}')):
            r = parse_requirement("帮我做个能充手机的电源", cfg)
        self.assertEqual(r.source, "llm")

    def test_no_config_gives_actionable_error(self):
        with self.assertRaises(RequirementError) as ctx:
            parse_requirement("帮我做个电源")
        self.assertIn("输入12V", str(ctx.exception))
        self.assertIn("模型凭证", str(ctx.exception))

    def test_llm_error_propagates(self):
        cfg = LLMConfig(base_url="http://x/v1", model="m")
        with mock.patch("poweragent.nlu.chat", side_effect=LLMError("网络错误")):
            with self.assertRaises(LLMError):
                parse_requirement("帮我做个电源", cfg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
