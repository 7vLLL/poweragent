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
return JSON.stringify({{ ok: true, proj, page: pages[0].uuid, uniq }});
"""


def add_part_js(device: str, x: float, y: float, rot: float, des: str) -> str:
    """用源数据接口放一个器件，properties 里带封装。"""
    return f"""
const dev = {json.dumps(device)};
const hits = await eda.lib_Device.search(dev, undefined, undefined, undefined, 5, 1);
if (!hits || !hits.length) return JSON.stringify({{ ok: false, why: '器件未找到: ' + dev }});
const h = hits.find(v => v.name === dev) || hits[0];
const props = {{}};
if (h.footprintName) props.Footprint = h.footprintName;
let res = null, err = null;
try {{
  res = await eda.sch_SourcePrimitiveComponent.add({{
    libraryUuid: h.libraryUuid, name: h.name,
    x: {x}, y: {y}, rotation: {rot},
    designator: {json.dumps(des)}, properties: props
  }});
}} catch (e) {{ err = String(e); }}
return JSON.stringify({{ ok: !err, res: res ? JSON.stringify(res).slice(0, 200) : null,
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


def build(spec: Any, with_pcb: bool = True, with_route: bool = False) -> dict[str, Any]:
    """完整流程：建工程 → 写盘放器件 → 读回 → 导入 PCB →（可选）布局布线。"""
    log: dict[str, Any] = {"steps": []}
    st = bridge.status()
    if not st["eda_connected"]:
        raise PcbFlowError("客户端未连接：先启动 Bridge 并在扩展面板点重连")

    proj = _js(new_project_js(spec.project))
    log["project"] = proj
    if not proj.get("ok"):
        raise PcbFlowError(f"建工程失败：{proj.get('why')}")

    placed, failed = [], []
    for p in spec.parts:
        r = _js(add_part_js(p.device, p.x, p.y, p.rot, p.des))
        (placed if r.get("ok") else failed).append({"des": p.des, **r})
    log["placed"] = len(placed)
    log["failed"] = failed
    log["placed_detail"] = placed

    log["readback"] = _js(read_back_js())

    if with_pcb:
        log["pcb"] = _js(import_pcb_js())
        if with_route:
            log["layout"] = _js(auto_layout_js())
            log["route"] = _js(auto_route_js())
            log["job"] = _js(job_status_js())
    return log
