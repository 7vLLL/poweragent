"""生成器的规格校验与脚本渲染测试（不依赖客户端）。"""

import json
import os
import sys
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent.builder import (Part, Net, Spec, render_js, summarize_drc,  # noqa: E402
                                resolve_allow_float, filter_drc, extract_json,
                                project_exists, run)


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

    def test_no_substring_false_negative(self):
        """白名单写 U1.1 时，U1.10 的真实悬空必须保留——子串匹配会漏掉它。"""
        raw = [{"type": "warn", "rule": "CHECKFLOATPIN",
                "primitives": [{"designator": "U1", "name": "10"}]},
               {"type": "warn", "rule": "CHECKFLOATPIN",
                "primitives": [{"designator": "U1", "name": "1"}]}]
        out = filter_drc(raw, ["U1.1"], {})
        self.assertEqual(len(out), 1)
        self.assertIn("U1.10", out[0])

    def test_none_is_reported_not_silently_passed(self):
        self.assertTrue(summarize_drc(None))


class TestSpecHardening(unittest.TestCase):
    """针对自检中发现的缺陷补的用例。"""

    def _base(self, **kw):
        return Spec(kw.pop("project", "Demo"),
                    parts=kw.pop("parts", [Part("U1", "D", 100, 100)]),
                    nets=kw.pop("nets", [Net("N", ["U1.1", "U1.2"])]), **kw)

    def test_empty_project_name_rejected(self):
        self.assertTrue(any("项目名" in p for p in self._base(project="").validate()))

    def test_project_name_with_illegal_chars_rejected(self):
        for bad in ("a b", "a'b", 'a"b', "a/b"):
            self.assertTrue(any("项目名" in p for p in self._base(project=bad).validate()),
                            f"{bad!r} 应被拒绝")

    def test_project_name_with_allowed_chars(self):
        for ok in ("Buck_1", "ldo-3v3", "ABC"):
            self.assertEqual(self._base(project=ok).validate(), [], f"{ok!r} 应通过")

    def test_too_close_parts_rejected(self):
        """器件过近会让引线重叠，重叠的引线会被合并成同一图元导致短路。"""
        s = self._base(parts=[Part("U1", "D", 100, 100), Part("C1", "D2", 105, 100)])
        self.assertTrue(any("距离过近" in p for p in s.validate()))

    def test_parts_far_enough_pass(self):
        s = self._base(parts=[Part("U1", "D", 100, 100), Part("C1", "D2", 200, 100)])
        self.assertEqual(s.validate(), [])


class TestAllowFloatArray(unittest.TestCase):
    def test_resolves_from_array_index(self):
        """同名多引脚时索引值是数组，取首个解析。"""
        pins = {"U1.NC": [{"num": "6", "name": "NC"}], "U1.6": {"num": "6"}}
        self.assertEqual(resolve_allow_float(["U1.NC"], pins), {"U1.6"})


class TestExtractJson(unittest.TestCase):
    """命令输出可能带多行 JSON 或前后噪声，解析不能只看最后一行。"""

    def test_single_line(self):
        self.assertEqual(extract_json('{"ok": true}'), {"ok": True})

    def test_pretty_printed_multiline(self):
        raw = 'noise\n{\n  "ok": true,\n  "value": {"steps": []}\n}\n'
        self.assertEqual(extract_json(raw), {"ok": True, "value": {"steps": []}})

    def test_skips_unbalanced_brace_before_json(self):
        raw = 'warn {not json} then {"ok": true, "n": 1}'
        self.assertEqual(extract_json(raw)["n"], 1)

    def test_returns_none_when_no_json(self):
        self.assertIsNone(extract_json("SESSION_NOT_FOUND"))

    def test_ignores_non_object_json(self):
        self.assertIsNone(extract_json("[1, 2, 3]"))


class TestRenderGuards(unittest.TestCase):
    """渲染出的脚本必须带上这轮加的防护。"""

    def test_rejects_unsupported_pin_rotation(self):
        js = render_js(_ldo_spec())
        self.assertIn("未支持（目前仅支持 0/180 水平引出）", js)

    def test_detects_collinear_overlap(self):
        """端点相等查不出「两条引线在同一 y 上部分交叠」，必须单独检测。"""
        js = render_js(_ldo_spec())
        self.assertIn("引线重叠：", js)

    def test_guards_empty_page_list(self):
        js = render_js(_ldo_spec())
        self.assertIn("工程创建后没有原理图页", js)

    def test_surfaces_designator_failure(self):
        js = render_js(_ldo_spec())
        self.assertIn("位号设置失败", js)


class TestStubValidation(unittest.TestCase):
    def test_zero_stub_rejected(self):
        s = Spec("X", [Part("U1", "D", 100, 100)], [Net("N", ["U1.1", "U1.2"])], stub=0)
        self.assertTrue(any("引线长度" in p for p in s.validate()))

    def test_negative_stub_rejected(self):
        s = Spec("X", [Part("U1", "D", 100, 100)], [Net("N", ["U1.1", "U1.2"])], stub=-5)
        self.assertTrue(any("引线长度" in p for p in s.validate()))

    def test_absurd_stub_rejected(self):
        s = Spec("X", [Part("U1", "D", 100, 100)], [Net("N", ["U1.1", "U1.2"])], stub=500)
        self.assertTrue(any("引线长度" in p for p in s.validate()))

    def test_non_numeric_coordinate_rejected(self):
        s = Spec("X", [Part("U1", "D", "abc", 100)], [Net("N", ["U1.1", "U1.2"])])
        self.assertTrue(any("坐标" in p for p in s.validate()))


class TestProjectGuard(unittest.TestCase):
    """同名工程会让客户端静默失败，必须在启动前拦住。"""

    def test_detects_existing_dir(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Demo"))
            self.assertEqual(project_exists("Demo", d), os.path.join(d, "Demo"))

    def test_returns_none_when_absent(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(project_exists("Demo", d))

    def test_script_checks_empty_create_result(self):
        js = render_js(_ldo_spec())
        self.assertIn("fatal: 'duplicate'", js)
        self.assertIn("同名工程已存在", js)


class TestExtractJsonPreference(unittest.TestCase):
    def test_prefers_object_with_value_over_noise(self):
        """客户端可能先打印无关对象，生成结果一定带 value。"""
        raw = '{"msg":"noise","n":1} then {"ok":true,"value":{"steps":[]}}'
        got = extract_json(raw)
        self.assertIn("value", got)

    def test_falls_back_to_first_object(self):
        self.assertEqual(extract_json('{"msg":"only noise"}'), {"msg": "only noise"})


class TestRunDiagnostics(unittest.TestCase):
    """生成失败时给出的阶段与提示必须能指导下一步，而不是一句「失败」。"""

    def _run_with(self, **kwargs):
        with mock.patch("subprocess.run") as m:
            m.return_value = SimpleNamespace(stdout=kwargs.get("stdout", ""),
                                             stderr=kwargs.get("stderr", ""))
            if kwargs.get("timeout"):
                m.side_effect = subprocess.TimeoutExpired(cmd="x", timeout=1)
            return run(_ldo_spec())

    def test_session_expired_detected(self):
        r = self._run_with(stdout="SESSION_NOT_FOUND")
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "session")
        self.assertIn("会话已失效", r["hint"])

    def test_truncated_output_detected(self):
        r = self._run_with(stdout="x" * 200_001)
        self.assertEqual(r["stage"], "truncated")

    def test_timeout_reported(self):
        r = self._run_with(timeout=True)
        self.assertEqual(r["stage"], "timeout")

    def test_empty_output_reported(self):
        r = self._run_with(stdout="", stderr="boom")
        self.assertEqual(r["stage"], "run")

    def test_invalid_spec_does_not_spawn_process(self):
        with mock.patch("subprocess.run") as m:
            r = run(Spec("", [Part("U1", "D", 0, 0)], [Net("N", ["U1.1", "U1.2"])]))
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "validate")
        m.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
