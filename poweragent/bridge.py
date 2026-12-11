"""通过官方 Bridge 在已打开的 EDA 里执行代码。

相比 CLI 的 `invoke`，Bridge 两个关键差别：
1. 单次执行没有 60 秒预算；
2. 工程上下文一直保持，可以连续多步操作同一个工程。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Optional

PORTS = range(49620, 49630)


class BridgeError(RuntimeError):
    """Bridge 不可用或客户端未连接。"""


def _get(port: int, path: str, timeout: float = 2.5) -> dict[str, Any]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(port: int, path: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # 脚本抛异常时服务端回 5xx，错误信息在 body 里，不读出来就只剩一行 HTTP Error
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            raise BridgeError(f"HTTP {exc.code}：{body[:300]}") from exc
        err = parsed.get("error") if isinstance(parsed, dict) else None
        raise BridgeError(f"HTTP {exc.code}：{str(err or parsed)[:300]}") from exc


def find_port() -> tuple[Optional[int], Optional[dict[str, Any]]]:
    """在 49620-49629 里找正在跑的 Bridge，返回端口与 health。"""
    for p in PORTS:
        try:
            d = _get(p, "/health")
        except (urllib.error.URLError, OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("service") == "easyeda-bridge":
            return p, d
    return None, None


def status() -> dict[str, Any]:
    port, health = find_port()
    return {
        "running": port is not None,
        "port": port,
        "eda_connected": bool((health or {}).get("edaConnected")),
        "windows": (health or {}).get("edaWindowCount", 0),
    }


def windows() -> list[dict[str, Any]]:
    """列出已连上桥接的 EDA 窗口。"""
    port, _ = find_port()
    if port is None:
        return []
    try:
        data = _get(port, "/eda-windows")
    except (urllib.error.URLError, OSError, ValueError):
        return []
    return (data or {}).get("windows") or []


def select_window(window_id: str) -> bool:
    """把某个窗口设为后续 execute 的目标。"""
    port, _ = find_port()
    if port is None:
        return False
    try:
        _post(port, "/eda-windows/select", {"windowId": window_id}, 5.0)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def execute(code: str, timeout: float = 600.0, window_id: Optional[str] = None) -> Any:
    """执行一段 EDA 扩展 API 脚本，返回脚本的返回值。"""
    port, health = find_port()
    if port is None:
        raise BridgeError("找不到 Bridge 服务：49620-49629 都没有响应，先启动 tools/start-bridge.bat")
    if not (health or {}).get("edaConnected"):
        raise BridgeError("Bridge 在跑，但客户端没连上（edaConnected: false）；到扩展面板点一次重连")
    payload = {"code": code}
    if window_id:
        payload["windowId"] = window_id
    resp = _post(port, "/execute", payload, timeout)
    # 实测响应结构：{"success": true, "result": <脚本返回值>, "windowId": "..."}
    if isinstance(resp, dict):
        if resp.get("success") is False:
            err = resp.get("error") or resp
            raise BridgeError(f"执行失败：{str(err)[:200]}")
        return resp.get("result")
    return resp
