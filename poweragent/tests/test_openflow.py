"""open 流程里可离线验证的部分：工程定位。

客户端相关的部分（打开工程、切 PCB 页）依赖真实环境，放在实跑里验证，
这里只锁纯文件系统逻辑，避免回归时无人可测。
"""

import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent import openflow  # noqa: E402


def make_project(root: str, name: str) -> str:
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    ep = os.path.join(d, name + ".eprj3")
    with open(ep, "w", encoding="utf-8") as fh:
        fh.write("{}")
    return ep


class TestFindProject(unittest.TestCase):
    def test_pick_named(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            make_project(d, "Alpha")
            with mock.patch.object(openflow, "PROJECTS_DIR", d):
                name, ep = openflow.find_project("Alpha")
            self.assertEqual(name, "Alpha")
            self.assertTrue(ep.endswith("Alpha.eprj3"))

    def test_missing_named_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(openflow, "PROJECTS_DIR", d):
                with self.assertRaises(openflow.OpenFlowError):
                    openflow.find_project("Nope")

    def test_latest_when_name_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            old = make_project(d, "Old")
            time.sleep(0.05)
            new = make_project(d, "New")
            os.utime(old, (time.time() - 3600, time.time() - 3600))
            with mock.patch.object(openflow, "PROJECTS_DIR", d):
                name, ep = openflow.find_project(None)
            self.assertEqual(name, "New")
            self.assertEqual(ep, new)

    def test_empty_dir_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(openflow, "PROJECTS_DIR", d):
                with self.assertRaises(openflow.OpenFlowError):
                    openflow.find_project(None)

    def test_ignores_dirs_without_eprj3(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "Junk"))
            make_project(d, "Real")
            with mock.patch.object(openflow, "PROJECTS_DIR", d):
                name, _ = openflow.find_project(None)
            self.assertEqual(name, "Real")


if __name__ == "__main__":
    unittest.main()
