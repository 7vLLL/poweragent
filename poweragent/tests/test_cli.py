"""CLI 的测试。全部不依赖客户端，用 calc / validate 两条不需要生成器的路径。"""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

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
        self.assertIn("9.38 µH", out.replace("9.38", "9.38"))
        self.assertIn("2.990 A", out)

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


class TestParser(unittest.TestCase):
    def test_requires_subcommand(self):
        with self.assertRaises(SystemExit):
            main([])

    def test_unknown_topology_rejected(self):
        with self.assertRaises(SystemExit):
            main(["validate", "--topology", "flyback"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
