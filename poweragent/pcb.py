"""通过 Bridge 生成工程：写盘方式放器件（带封装）、连线、导入 PCB、布局布线。

与 builder.py 的 CLI 路径的区别：CLI 的 create() 属画布 API，封装标记不落盘，
PCB 导入后是空板；这里改用 sch_SourcePrimitiveComponent.add 直接写源数据。
"""

from __future__ import annotations

import json
from typing import Any

from . import bridge


class PcbFlowError(RuntimeError):
    pass


def _js(script: str) -> Any:
    out = bridge.execute(script)
    if isinstance(out, str):
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return out
    return out


def new_project_js(name: str) -> str:
    return f"""
const nm = {json.dumps(name)};
const uniq = nm.toLowerCase().replace(/[^a-z0-9-]/g, '') + '-' + Date.now().toString(36).slice(-4);
const proj = await eda.dmt_Project.createProject(nm, uniq);
if (!proj) return JSON.stringify({{ ok: false, why: 'createProject 返回空', uniq }});
await new Promise(s => setTimeout(s, 1200));
await eda.dmt_Project.openProject(proj);
const board = await eda.dmt_Board.createBoard();
const sch = await eda.dmt_Schematic.createSchematic(board);
await new Promise(s => setTimeout(s, 1000));
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
if (!pages || !pages.length) return JSON.stringify({{ ok: false, why: '没有原理图页' }});
await eda.dmt_EditorControl.openDocument(pages[0].uuid);
await new Promise(s => setTimeout(s, 800));
let pcb = null;
try {{ pcb = await eda.dmt_Pcb.createPcb(); }} catch (e) {{ }}
return JSON.stringify({{ ok: true, proj, page: pages[0].uuid, pages: pages.map(v => v.name), uniq }});
"""


def add_part_js(project_id: str, device: str, x: float, y: float, rot: float, des: str) -> str:
    """用源数据接口放一个器件。

    两个实测约束：
    - projectId 是必填参数（文档没写，缺了报 PARAM_REQUIRED）；
    - 封装由内部维护，properties 里传 Footprint 会被拒（PARAM_INVALID），
      器件库绑定的封装会自动带进工程。
    """
    return f"""
const projId = {json.dumps(project_id)};
// schematicName / pageName 必须取自当前工程自己的树：getAllSchematicsInfo 是跨工程的，
// 同名的 Schematic1 会有多个，传进去直接报「原理图名称不唯一」
const cur = await eda.dmt_Project.getCurrentProjectInfo();
const boards = (cur.data || []).filter(d => d.itemType === 'Board');
const board = boards[boards.length - 1];
const sname = board && board.schematic ? board.schematic.name : 'Schematic1';
const pname = (board && board.schematic && board.schematic.page && board.schematic.page.name) || 'P1';
const dev = {json.dumps(device)};
const hits = await eda.lib_Device.search(dev, undefined, undefined, undefined, 5, 1);
if (!hits || !hits.length) return JSON.stringify({{ ok: false, why: '器件未找到: ' + dev }});
const h = hits.find(v => v.name === dev) || hits[0];
let res = null, err = null;
try {{
  res = await eda.sch_SourcePrimitiveComponent.add({{
    projectId: projId, schematicName: sname, pageName: pname,
    libraryUuid: h.libraryUuid, name: h.name,
    x: {x}, y: {y}, rotation: {rot}, designator: {json.dumps(des)}
  }});
}} catch (e) {{ err = String(e); }}
const ok = res && res.ok !== false;
return JSON.stringify({{ ok: ok, code: res && res.error ? res.error.code : null,
                          msg: res && res.error ? String(res.error.message).slice(0, 120) : null,
                          err, footprint: h.footprintName || null }});
"""


def read_back_js() -> str:
    """读回当前页器件与它们的封装，用于核实 add 是否真的写进了工程数据。"""
    return """
const all = await eda.sch_PrimitiveComponent.getAll();
const rows = [];
for (const c of (all || [])) {
  let des = null, fp = null;
  try { des = c.getState_Designator ? c.getState_Designator() : null; } catch (e) { }
  rows.push({ id: c.primitiveId, des });
}
return JSON.stringify({ count: (all || []).length, rows: rows.slice(0, 20) });
"""


def import_pcb_js() -> str:
    return """
const r = { steps: [] };
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
r.pcbs = (pcbs || []).length;
if (pcbs && pcbs.length) {
  await eda.dmt_EditorControl.openDocument(pcbs[pcbs.length - 1].uuid);
  await new Promise(s => setTimeout(s, 1500));
  r.import = String(await eda.pcb_Document.importChanges());
  await new Promise(s => setTimeout(s, 3000));
  const comps = await eda.pcb_PrimitiveComponent.getAll();
  r.components = (comps || []).length;
  r.sample = (comps || []).slice(0, 6).map(c => c.designator || c.primitiveId);
  try { await eda.pcb_Document.save(); } catch (e) { }
}
return JSON.stringify(r);
"""


def auto_layout_js() -> str:
    return """
const out = {};
try { out.layout = String(await eda.pcb_Document.startAutoLayout()); }
catch (e) { out.layoutErr = String(e).slice(0, 160); }
return JSON.stringify(out);
"""


def auto_route_js() -> str:
    return """
const out = {};
try { out.route = String(await eda.pcb_Document.startUltraFastAutoRouting()); }
catch (e) { out.routeErr = String(e).slice(0, 160); }
return JSON.stringify(out);
"""


def job_status_js() -> str:
    return """
const out = {};
try { out.job = JSON.stringify(await eda.pcb_Document.getAutoJobStatus()).slice(0, 300); }
catch (e) { out.err = String(e).slice(0, 120); }
return JSON.stringify(out);
"""


def ground_flags_js(pins: list[list[float]]) -> str:
    """给每个 GND 引脚旁边画一个地符号（之前图里完全没有地符号）。"""
    pts = json.dumps(pins)
    return f"""
const pts = {pts};
const out = {{ ok: 0, fail: 0 }};
for (const p of pts) {{
  try {{
    await eda.sch_PrimitiveComponent.createNetFlag('Ground', 'GND', p[0], p[1] - 28, 0, false);
    out.ok++;
  }} catch (e) {{ out.fail++; }}
}}
return JSON.stringify(out);
"""


def pins_js() -> str:
    """读出所有器件的引脚：位号、引脚号、引脚名、网络名与绝对坐标。"""
    return """
const out = [];
const comps = await eda.sch_PrimitiveComponent.getAll();
for (const c of (comps || [])) {
  const des = c.getState_Designator ? c.getState_Designator() : (c.designator || null);
  try {
    const ps = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    for (const p of (ps || [])) {
      out.push({ des: des, num: String(p.pinNumber ?? ''), name: String(p.pinName ?? ''),
                 net: String(p.net ?? ''), x: p.x, y: p.y });
    }
  } catch (e) { }
}
return JSON.stringify(out);
"""


def wires_js(links: list[list[float]]) -> str:
    """按端点画线（每段一个网络名）。"""
    segs = json.dumps(links)
    return f"""
const segs = {segs};
const out = {{ ok: 0, fail: 0 }};
for (const s of segs) {{
  try {{
    await eda.sch_PrimitiveWire.create([[s[0], s[1], s[2], s[3]]], s[4]);
    out.ok++;
  }} catch (e) {{ out.fail++; }}
}}
return JSON.stringify(out);
"""


def save_js() -> str:
    return 'try { await eda.sch_Document.save(); return JSON.stringify({saved:true}); } catch(e) { return JSON.stringify({saved:false, err:String(e).slice(0,120)}); }'


def build(spec: Any, with_pcb: bool = True, with_route: bool = False,
          with_gnd: bool = True) -> dict[str, Any]:
    """完整流程：建工程 → 写盘放器件 → 连线 → 地符号 → 保存 →（可选）导入 PCB。"""
    log: dict[str, Any] = {"steps": []}
    st = bridge.status()
    if not st["eda_connected"]:
        raise PcbFlowError("客户端未连接：先启动 Bridge 并在扩展面板点重连")

    proj = _js(new_project_js(spec.project))
    log["project"] = proj
    if not proj.get("ok"):
        raise PcbFlowError(f"建工程失败：{proj.get('why')}")

    # 1) 写盘放器件
    placed, failed = [], []
    for p in spec.parts:
        r = _js(add_part_js(proj["proj"], p.device, p.x, p.y, p.rot, p.des))
        (placed if r.get("ok") else failed).append({"des": p.des, **r})
    log["placed"] = len(placed)
    log["failed"] = failed
    log["pages"] = proj.get("pages")

    # 2) 读回引脚，建立「位号.引脚名」→ 坐标
    pins = _js(pins_js()) or []
    log["pin_count"] = len(pins)
    index: dict[str, tuple[float, float]] = {}
    for p in pins:
        for key in (p.get("name"), p.get("num")):
            if key:
                index[f"{p['des']}.{key}"] = (p["x"], p["y"])

    # 3) 按网络画线（同网络两两相连，只画相邻一对，其余靠网络名）
    segs: list[list[Any]] = []
    gnd_points: list[list[float]] = []
    for net in spec.nets:
        coords = [index[k] for k in net.pins if k in index]
        if net.name.upper() == "GND":
            gnd_points.extend([[c[0], c[1]] for c in coords])
        if len(coords) < 2:
            continue
        a, b = coords[0], coords[1]
        segs.append([a[0], a[1], b[0], b[1], net.name])
    if segs:
        log["wires"] = _js(wires_js(segs))

    # 4) 地符号：每个 GND 引脚旁一个
    if with_gnd and gnd_points:
        log["gnd"] = _js(ground_flags_js(gnd_points))

    log["saved"] = _js(save_js())

    if with_pcb:
        try:
            log["pcb"] = _js(import_pcb_js())
        except Exception as exc:
            log["pcb_error"] = str(exc)[:160]
    return log
