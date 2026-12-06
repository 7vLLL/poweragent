"""生成器的规格校验与脚本渲染测试（不依赖客户端）。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.builder import Part, Net, Spec, render_js, summarize_drc  # noqa: E402


def _ldo_spec() -> Spec:
    return Spec(
        project="LdoDemo",
        parts=[
            Part("U1", "AMS1117-3.3_C6186", 300, 300),
            Part("C1", "CC0603KRX7R9BB104", 200, 300),
            Part("C2", "CC0603KRX7R9BB104", 400, 300),
        ],
        nets=[
            Net("VIN", ["C1.1", "U1.3"]),
            Net("GND", ["C1.2", "U1.1", "C2.2"]),
            Net("VOUT", ["C2.1", "U1.2"]),
        ],
    )


class TestSpecValidate(unittest.TestCase):
    def test_valid_spec_has_no_problem(self):
        self.assertEqual(_ldo_spec().validate(), [])

    def test_empty_parts(self):
        s = Spec("X", parts=[], nets=[Net("N", ["A.1", "A.2"])])
        self.assertTrue(any("器件" in p for p in s.validate()))

    def test_empty_nets(self):
        s = Spec("X", parts=[Part("U1", "D", 0, 0)], nets=[])
        self.assertTrue(any("网络" in p for p in s.validate()))

    def test_duplicate_designator(self):
        s = Spec("X",
                 parts=[Part("U1", "D", 0, 0), Part("U1", "D2", 50, 0)],
                 nets=[Net("N", ["U1.1", "U1.2"])])
        self.assertTrue(any("位号重复" in p for p in s.validate()))

    def test_net_with_single_pin(self):
        s = Spec("X", parts=[Part("U1", "D", 0, 0)], nets=[Net("N", ["U1.1"])])
        self.assertTrue(any("无法连线" in p for p in s.validate()))

    def test_bad_pin_format(self):
        s = Spec("X", parts=[Part("U1", "D", 0, 0)], nets=[Net("N", ["U1", "U1.2"])])
        self.assertTrue(any("格式错误" in p for p in s.validate()))

    def test_unknown_designator(self):
        s = Spec("X", parts=[Part("U1", "D", 0, 0)], nets=[Net("N", ["U1.1", "U9.2"])])
        self.assertTrue(any("不存在的位号" in p for p in s.validate()))


class TestRenderJs(unittest.TestCase):
    def test_contains_parts_and_nets(self):
        js = render_js(_ldo_spec())
        self.assertIn("AMS1117-3.3_C6186", js)
        self.assertIn("VOUT", js)
        self.assertIn("getAllPinsByPrimitiveId", js)

    def test_spec_payload_is_valid_json(self):
        js = render_js(_ldo_spec())
        start = js.index("const SPEC = ") + len("const SPEC = ")
        end = js.index(";", start)
        payload = json.loads(js[start:end])
        self.assertEqual(len(payload["parts"]), 3)
        self.assertEqual(payload["nets"][2]["name"], "VOUT")

    def test_no_unreplaced_placeholder(self):
        js = render_js(_ldo_spec())
        self.assertNotIn("__SPEC__", js)


class TestDrcSummary(unittest.TestCase):
    """样本取自实测返回，不是构造的。"""

    REAL = [{"type": "warn", "rule": "CHECKFLOATPIN",
             "primitives": [{"primitiveId": "b09fa099a6052746-e14",
                             "sheet": "b5d8e2789e605f3a",
                             "designator": "U1", "name": "4"}]}]

    def test_real_violation_is_readable(self):
        out = summarize_drc(self.REAL)
        self.assertEqual(len(out), 1)
        self.assertIn("引脚悬空", out[0])
        self.assertIn("U1.4", out[0])

    def test_empty_list_means_pass(self):
        self.assertEqual(summarize_drc([]), [])

    def test_bool_true_means_pass(self):
        self.assertEqual(summarize_drc(True), [])

    def test_unknown_rule_kept_verbatim(self):
        out = summarize_drc([{"type": "error", "rule": "SOME_NEW_RULE", "primitives": []}])
        self.assertIn("SOME_NEW_RULE", out[0])

    def test_none_is_reported_not_silently_passed(self):
        self.assertTrue(summarize_drc(None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
