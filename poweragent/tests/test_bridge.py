"""桥接与 PCB 流程的轻量断言（不依赖客户端在线）。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from poweragent import bridge, pcb  # noqa: E402


class TestBridgeStatus(unittest.TestCase):
    def test_status_shape(self) -> None:
        st = bridge.status()
        for key in ("running", "port", "eda_connected", "windows"):
            self.assertIn(key, st)
        if st["running"]:
            self.assertIn(st["port"], range(49620, 49630))

    def test_execute_raises_when_disconnected(self) -> None:
        st = bridge.status()
        if st["running"] and st["eda_connected"]:
            self.skipTest("客户端已连接，跳过未连接分支")
        with self.assertRaises(bridge.BridgeError) as ctx:
            bridge.execute("return 1")
        self.assertIn("Bridge", str(ctx.exception))


class TestScripts(unittest.TestCase):
    def test_add_part_js_carries_context(self) -> None:
        js = pcb.add_part_js("proj-abc", "TPS54302DDCR_C316459", 500, 400, 0, "U1")
        self.assertIn("sch_SourcePrimitiveComponent.add", js)
        # 三个上下文参数缺一不可（实测逐个报 PARAM_REQUIRED）
        self.assertIn("projectId", js)
        self.assertIn("schematicName", js)
        self.assertIn("pageName", js)
        self.assertIn("proj-abc", js)
        self.assertIn('"U1"', js)
        # 封装不能经 properties 传入
        self.assertNotIn("properties: props", js)

    def test_new_project_js_unique_name(self) -> None:
        js = pcb.new_project_js("MyBoard")
        self.assertIn("createProject", js)
        self.assertIn("Date.now().toString(36)", js)   # 唯一名后缀
        self.assertIn('"MyBoard"', js)

    def test_import_js_reads_components(self) -> None:
        js = pcb.import_pcb_js()
        self.assertIn("importChanges", js)
        self.assertIn("pcb_PrimitiveComponent.getAll", js)


if __name__ == "__main__":
    unittest.main()
