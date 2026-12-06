"""CLI 的测试。全部不依赖客户端，用 calc / validate 两条不需要生成器的路径。"""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from unittest import mock  # noqa: E402

from poweragent.cli import main  # noqa: E402


def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()


class TestCalcCommand(unittest.TestCase):
    def test_buck_case(self):
        code, out = run_cli(["calc", "--vin", "12", "--vout", "3.3", "--iout", "2"])
        self.assertEqual(code, 0)
        self.assertIn("buck", out)
        self.assertIn("7.97 µH", out)
        self.assertIn("2.990 A", out)
        self.assertIn("0.2750（理想）", out)
        # 两种占空比口径都要给，避免读者拿含效率的 D 去反算电感
        self.assertIn("0.3235（含效率估算）", out)

    def test_ldo_case(self):
        code, out = run_cli(["calc", "--vin", "3.6", "--vout", "3.3", "--iout", "0.1"])
        self.assertEqual(code, 0)
        self.assertIn("ldo", out)
        self.assertIn("0.030 W", out)

    def test_negative_current_rejected(self):
        code, _ = run_cli(["calc", "--vin", "12", "--vout", "3.3", "--iout", "-1"])
        self.assertEqual(code, 2)

    def test_zero_vin_rejected(self):
        code, _ = run_cli(["calc", "--vin", "0", "--vout", "3.3", "--iout", "1"])
        self.assertEqual(code, 2)


class TestValidateCommand(unittest.TestCase):
    def test_all_topologies_pass(self):
        for topo in ("ldo", "buck", "boost"):
            code, out = run_cli(["validate", "--topology", topo])
            self.assertEqual(code, 0, f"{topo} 校验应通过：{out}")
            self.assertIn("校验通过", out)

    def test_counts_reported(self):
        _, out = run_cli(["validate", "--topology", "buck"])
        self.assertIn("器件：7 个", out)
        self.assertIn("网络：6 个", out)
        # 必须显示「实际输出电压」，否则无法核验分压电阻选得对不对
        self.assertIn("实际 3.33 V", out)
        self.assertIn("目标 3.30 V", out)

    def test_unsupported_vout_returns_2(self):
        code, _ = run_cli(["validate", "--topology", "ldo", "--vout", "5"])
        self.assertEqual(code, 2)

    def test_out_of_table_current_returns_2(self):
        """器件表凑不出所需电感时必须报错退出，不能静默降级（9V→1.2V/0.1A 需约 69µH）。"""
        code, _ = run_cli(["validate", "--topology", "buck", "--vin", "9",
                           "--vout", "1.2", "--iout", "0.1"])
        self.assertEqual(code, 2)


class TestParser(unittest.TestCase):
    def test_requires_subcommand(self):
        with self.assertRaises(SystemExit):
            main([])

    def test_unknown_topology_rejected(self):
        with self.assertRaises(SystemExit):
            main(["validate", "--topology", "flyback"])


class TestDuplicateProject(unittest.TestCase):
    def test_existing_project_name_exits_2_without_running(self):
        """同名工程预检失败时直接退出 2，不启动客户端、不产生级联误报。"""
        # project_exists 在 _print_gen 内部从 builder 导入，因此补丁打在 builder 上
        with mock.patch("poweragent.builder.project_exists", return_value="/tmp/Demo"):
            code, out = run_cli(["gen", "--topology", "buck", "--project", "Demo"])
        self.assertEqual(code, 2)
        self.assertIn("已存在", out)
        self.assertIn("请换一个 --project", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
