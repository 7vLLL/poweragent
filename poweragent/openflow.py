"""把「生成完 → 客户端打开工程 → 停在 PCB 页」这条路径做顺。

为什么需要单独一层：导入变更在图形会话里要人点一次确认面板，命令行与桥接都
点不到（实测 importChanges 阻塞到 30 秒超时）。所以这里做的是把人和那一下
点击放到同一屏：工程打开、PCB 文档激活、板上现状打印清楚，人只需按提示点一下。

依赖两条通道，缺一补一：
- Bridge（127.0.0.1:49620-49629）：用来查 PCB 文档、切文档、读板上器件数；
- CLI（lceda-pro open --path）：用来把工程拉进图形客户端。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from typing import Any, Optional

from . import bridge

PROJECTS_DIR = os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")
DESKTOP_ENTRY = os.path.join(os.path.expanduser("~"), "Desktop", "EasyEDA Bridge.bat")


class OpenFlowError(RuntimeError):
    pass


def find_project(name: Optional[str]) -> tuple[str, str]:
    """返回 (工程名, .eprj3 绝对路径)。name 为空时取最近修改的那个工程。"""
    if not os.path.isdir(PROJECTS_DIR):
        raise OpenFlowError(f"客户端工程目录不存在：{PROJECTS_DIR}")
    if name:
        ep = os.path.join(PROJECTS_DIR, name, name + ".eprj3")
        if not os.path.isfile(ep):
            raise OpenFlowError(f"找不到工程：{ep}")
        return name, ep

    cands = []
    for d in os.listdir(PROJECTS_DIR):
        ep = os.path.join(PROJECTS_DIR, d, d + ".eprj3")
        if os.path.isfile(ep):
            cands.append((os.path.getmtime(ep), d, ep))
    if not cands:
        raise OpenFlowError("工程目录里没有 .eprj3，先跑一次 gen")
    cands.sort(reverse=True)
    _, d, ep = cands[0]
    return d, ep


def _js(code: str, window_id: Optional[str] = None) -> Any:
    out = bridge.execute(code, window_id=window_id)
    if isinstance(out, str):
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return out
    return out


def ensure_bridge(timeout: float = 30.0) -> dict[str, Any]:
    """桥接没起就起，用独立进程组启动，避免被当前命令的子进程回收。

    不走桌面 bat 的原因是 bat 里还有 npm 依赖检查与 `pause`，出错时只能靠人看窗口；
    这里直接拉 node 主程序并把输出写进日志文件，失败时能把原因读出来。
    """
    st = bridge.status()
    if st["running"]:
        return st

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "tools", "easyeda-api", "scripts", "bridge-server.mjs")
    cwd = os.path.dirname(os.path.dirname(script))
    node = shutil.which("node")
    if not script or not os.path.isfile(script):
        raise OpenFlowError(f"找不到桥接源码：{script}")
    if not node:
        raise OpenFlowError("找不到 node（需要 Node.js 18 以上并把 node 加进 PATH）")

    log_path = os.path.join(root, "_bridge.log")
    log = open(log_path, "ab")
    # DETACHED_PROCESS：脱离当前控制台与进程组，命令结束后不会被一起收掉
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([node, script], cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, creationflags=flags)

    deadline = time.time() + timeout
    ok_times = 0
    while time.time() < deadline:
        time.sleep(1.5)
        if bridge.status()["running"]:
            ok_times += 1
            if ok_times >= 2:      # 连续两次探到才算稳，避免刚起来又挂
                return bridge.status()
        else:
            ok_times = 0
    tail = ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            tail = "".join(fh.readlines()[-6:])
    except OSError:
        pass
    raise OpenFlowError(f"桥接 {timeout:.0f} 秒内没起来；日志 {log_path} 尾部：{tail.strip()[:300]}")


def open_in_client(ep: str, timeout: float = 75.0) -> dict[str, Any]:
    """把工程拉进图形客户端，并把后续调用锁到那一个窗口。

    客户端开新工程时会重建窗口，扩展随之重连；同时此前跑 CLI 留下的 headless
    实例也会挂在桥接上（实测一次跑出 4 个窗口）。若不指定窗口，
    execute 会落在 activeWindowId 上，可能查到别的工程的板——所以这里逐个窗口
    问一次「你当前是哪个工程」，命中目标才算就绪，并把它设为活动窗口。
    """
    subprocess.Popen(["lceda-pro", "open", "--path", ep],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    want = os.path.splitext(os.path.basename(ep))[0]
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        time.sleep(2.0)
        last = bridge.status()
        if not last["eda_connected"]:
            continue
        for win in bridge.windows():
            wid = win.get("windowId")
            if not wid:
                continue
            try:
                cur = _js("const p = await eda.dmt_Project.getCurrentProjectInfo();"
                          "return JSON.stringify({name: p.friendlyName});", window_id=wid)
            except bridge.BridgeError:
                continue
            if isinstance(cur, dict) and cur.get("name") == want:
                bridge.select_window(wid)
                return {**last, "project": want, "windowId": wid}
    raise OpenFlowError(
        "客户端已启动但没切到目标工程（或扩展没连上）；在扩展面板点一次「重连」后重跑"
        f"（当前状态：{last}）")


def ensure_pcb_doc(prune_empty: bool = True) -> dict[str, Any]:
    """工程里没有 PCB 文档就建一个；有多余空板就收掉，只留一块。

    建完必须轮询确认：新建后立刻查列表可能还是 0（工程树刷新滞后），
    只查一次会误判「没建成」，于是重复创建——本项目实测攒出过 3 块空板。
    """
    info = _js("""
const l = await eda.dmt_Pcb.getAllPcbsInfo();
return JSON.stringify({count: (l||[]).length, names: (l||[]).map(v => v.name)});
""")
    if not info.get("count"):
        _js("try { await eda.dmt_Pcb.createPcb(); return 'created'; } "
            "catch (e) { return String(e); }")
        for _ in range(6):
            time.sleep(1.5)
            info = _js("""
const l = await eda.dmt_Pcb.getAllPcbsInfo();
return JSON.stringify({count: (l||[]).length, names: (l||[]).map(v => v.name)});
""")
            if info.get("count"):
                break
    if prune_empty and info.get("count", 0) > 1:
        info["pruned"] = prune_empty_boards()
        info = _js("""
const l = await eda.dmt_Pcb.getAllPcbsInfo();
return JSON.stringify({count: (l||[]).length, names: (l||[]).map(v => v.name)});
""") | {"pruned": info["pruned"]}
    return info


def prune_empty_boards() -> dict[str, Any]:
    """删掉没有器件的多余 PCB，最后一块保留。有器件的板一律不碰。"""
    return _js("""
const list = await eda.dmt_Pcb.getAllPcbsInfo();
if (!list || list.length < 2) return JSON.stringify({removed: [], kept: list ? list.length : 0});
const keep = list[list.length - 1];
const removed = [];
for (const p of list) {
  if (p.uuid === keep.uuid) continue;
  await eda.dmt_EditorControl.openDocument(p.uuid);
  await new Promise(s => setTimeout(s, 1200));
  let n = -1;
  try { n = ((await eda.pcb_PrimitiveComponent.getAll()) || []).length; } catch (e) { n = -1; }
  if (n === 0) {
    try { await eda.dmt_Pcb.deletePcb(p.uuid); removed.push(p.name); } catch (e) { }
  }
}
await eda.dmt_EditorControl.openDocument(keep.uuid);
await new Promise(s => setTimeout(s, 1200));
return JSON.stringify({removed, kept: 1});
""")


def goto_pcb() -> dict[str, Any]:
    """切到 PCB 文档并核对确实切过去了。

    判定用 pcb_PrimitiveComponent.getAll()：在原理图上下文里它对 null 取长度会抛
    「Cannot read properties of null」，在 PCB 上下文里返回数组（可能为空）——
    这是唯一能确定性区分两个上下文的信号（实测）。
    """
    res = _js("""
const l = await eda.dmt_Pcb.getAllPcbsInfo();
if (!l || !l.length) return JSON.stringify({ok: false, why: 'no pcb'});
const target = l[l.length - 1];
await eda.dmt_EditorControl.openDocument(target.uuid);
await new Promise(s => setTimeout(s, 2500));
let comps = null, err = null;
try { comps = await eda.pcb_PrimitiveComponent.getAll(); } catch (e) { err = String(e).slice(0, 120); }
return JSON.stringify({ok: Array.isArray(comps), pcb: target.name, components: (comps || []).length,
                       sample: (comps || []).slice(0, 6).map(c => c.designator || c.primitiveId), err});
""")
    return res


def layout_and_route() -> dict[str, Any]:
    """板上已有器件时才能谈布局与布线；空的直接跳过，不假装成功。"""
    return _js("""
const out = {};
const comps = await eda.pcb_PrimitiveComponent.getAll();
out.components = (comps || []).length;
if (!out.components) { out.skipped = '板上没有器件，先完成导入变更'; return JSON.stringify(out); }
try { out.layout = String(await eda.pcb_Document.startAutoLayout()); } catch (e) { out.layoutErr = String(e).slice(0, 160); }
await new Promise(s => setTimeout(s, 3000));
try { out.route = String(await eda.pcb_Document.startUltraFastAutoRouting()); } catch (e) { out.routeErr = String(e).slice(0, 160); }
return JSON.stringify(out);
""")


def run(project: Optional[str] = None, do_layout: bool = False) -> dict[str, Any]:
    """完整动作：找工程 → 起桥接 → 打开工程 → 确保 PCB 文档 → 切到 PCB →（可选）布局布线。"""
    log: dict[str, Any] = {}
    name, ep = find_project(project)
    log["project"] = name
    log["eprj3"] = ep

    st = ensure_bridge()
    log["bridge"] = {"port": st["port"], "was_running": st["eda_connected"]}

    log["client"] = open_in_client(ep)
    log["pcb_docs"] = ensure_pcb_doc()
    log["goto"] = goto_pcb()
    if do_layout:
        log["layout"] = layout_and_route()
    return log
