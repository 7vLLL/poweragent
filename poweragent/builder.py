"""把设计规格变成嘉立创EDA 工程。

实现方式：生成一段 EDA API 调用序列（JS），交给 `lceda-pro invoke --code` 执行。
不在 Python 侧直接调用 API，原因是实测发现 headless 会话存活只有几十秒，
跨命令必然 SESSION_NOT_FOUND —— 因此启动会话与全部操作必须写在同一条命令里，
把操作序列化成脚本是唯一可靠的做法。

规格（spec）结构：

    {
      "project": "BuckDemo",
      "parts": [
        {"des": "U1", "device": "AMS1117-3.3_C6186", "x": 200, "y": 300, "rot": 0},
        ...
      ],
      "nets": [
        {"name": "VIN", "pins": ["U1.3", "C1.1"]},
        ...
      ]
    }

连线规则：每个网络取第一个引脚为锚点，其余引脚各拉一条线到锚点。
这是原理图绘制的常见做法，也避免了自动布线求解。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class Part:
    des: str               # 位号，如 U1
    device: str            # 器件名（用于 lib_Device.search 精确检索）
    x: float
    y: float
    rot: float = 0.0


@dataclass
class Net:
    name: str
    pins: list[str] = field(default_factory=list)   # 形如 "U1.3"


@dataclass
class Spec:
    project: str
    parts: list[Part] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    stub: float = 15.0      # 每个引脚引线长度（单位 10mil），不能太长以免撞到相邻引脚
    drc: bool = True        # 生成后跑一次原理图 DRC
    allow_float: list[str] = field(default_factory=list)  # 设计上就该悬空的引脚，如 NC

    def validate(self) -> list[str]:
        """生成前自检，返回问题列表。空列表表示可生成。"""
        problems: list[str] = []
        if not self.parts:
            problems.append("没有任何器件")
        if not self.nets:
            problems.append("没有任何网络")
        des_set = {p.des for p in self.parts}
        if len(des_set) != len(self.parts):
            problems.append("位号重复")
        for p in self.parts:
            if not p.des or not p.device:
                problems.append(f"器件信息不完整：{p}")
        for n in self.nets:
            if len(n.pins) < 2:
                problems.append(f"网络 {n.name} 只有 {len(n.pins)} 个引脚，无法连线")
            for pin in n.pins:
                if "." not in pin:
                    problems.append(f"网络 {n.name} 的引脚格式错误：{pin}（应为 位号.引脚号）")
                    continue
                des = pin.split(".", 1)[0]
                if des not in des_set:
                    problems.append(f"网络 {n.name} 引用了不存在的位号：{des}")
        return problems


_JS_TEMPLATE = r"""
const SPEC = __SPEC__;
const r = { steps: [], pins: {}, errors: [] };
const wait = (ms) => new Promise(s => setTimeout(s, ms));

const proj = await eda.dmt_Project.createProject(SPEC.project, SPEC.project.toLowerCase());
await wait(900);
await eda.dmt_Project.openProject(proj);
await wait(2600);
const board = await eda.dmt_Board.createBoard();
const sch = await eda.dmt_Schematic.createSchematic(board);
await wait(1600);
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
await eda.dmt_EditorControl.openDocument(pages[0].uuid);
await wait(1400);

// 1) 放置器件并建立「位号.引脚号 → 绝对坐标」索引
for (const p of SPEC.parts) {
  try {
    const hits = await eda.lib_Device.search(p.device, undefined, undefined, undefined, 5, 1);
    if (!hits || !hits.length) { r.errors.push('器件未找到: ' + p.device); continue; }
    const hit = hits.find(x => x.name === p.device) || hits[0];
    const c = await eda.sch_PrimitiveComponent.create(hit, p.x, p.y, undefined, p.rot, false, true, true);
    if (p.des) { try { await eda.sch_PrimitiveComponent.modify(c.primitiveId, { designator: p.des }); } catch(e) {} }
    const pinList = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    for (const pin of (pinList || [])) {
      const rec = { x: pin.x, y: pin.y, rot: pin.rotation, name: pin.pinName, num: String(pin.pinNumber) };
      r.pins[p.des + '.' + pin.pinNumber] = rec;
      // 同时按功能名建索引：设计中用 U1.VIN / U1.SW 这种写法更稳，
      // 换芯片时不必改连接表。同名引脚（如多个 GND）以后出现的为准。
      if (pin.pinName) r.pins[p.des + '.' + pin.pinName] = rec;
    }
    r.steps.push('placed ' + p.des + ' pins=' + (pinList || []).length);
  } catch (e) {
    r.errors.push('放置失败 ' + p.des + ': ' + e);
  }
}
await wait(1200);

// 2) 连线采用「短线 + 网络名」而非长线互连
//    实测教训：长线会把多个网络合并进同一个 WIRE 图元，网络名全挂在一个图元上，
//    结果 VIN/GND/VOUT 电气上被短接。原理图的标准做法是每个引脚拉一小段引线并标网络名，
//    同名网络靠名字隐式连通，这样各网络图元独立，不会合并。
for (const n of SPEC.nets) {
  for (const k of n.pins) {
    const p = r.pins[k];
    if (!p) { r.errors.push('引脚坐标缺失: ' + k); continue; }
    try {
      // 引脚朝向决定引线方向：rot 180 表示引脚在器件左侧，必须向左引出，
      // 否则引线会穿进器件本体
      const dir = (p.rot === 180) ? -1 : 1;
      await eda.sch_PrimitiveWire.create([[p.x, p.y, p.x + dir * SPEC.stub, p.y]], n.name);
      r.steps.push('stub ' + n.name + ' @' + k + ' dir=' + dir);
    } catch (e) {
      r.errors.push('引线失败 ' + n.name + ' @' + k + ': ' + e);
    }
  }
}
await wait(1400);
try { await eda.sch_Document.save(); r.saved = true; } catch(e) { r.errors.push('保存失败: ' + e); }
await wait(900);
if (SPEC.drc) {
  try { r.drcPass = await eda.sch_Drc.check(true, false, true); }
  catch (e) { r.drcError = String(e); }
}
r.projectUuid = proj;
return r;
"""


def render_js(spec: Spec) -> str:
    """把规格渲染成 EDA API 调用脚本。"""
    payload = {
        "project": spec.project,
        "stub": spec.stub,
        "drc": spec.drc,
        "parts": [{"des": p.des, "device": p.device, "x": p.x, "y": p.y, "rot": p.rot}
                  for p in spec.parts],
        "nets": [{"name": n.name, "pins": n.pins} for n in spec.nets],
    }
    return _JS_TEMPLATE.replace("__SPEC__", json.dumps(payload, ensure_ascii=False))


def run(spec: Spec, lceda: str = "lceda-pro", timeout: int = 240) -> dict[str, Any]:
    """执行生成。

    启动会话与 invoke 必须在同一条命令里完成——实测跨命令会话必失效，
    所以这里用 shell 一条命令串联，而不是分两次 subprocess 调用。
    """
    problems = spec.validate()
    if problems:
        return {"ok": False, "stage": "validate", "problems": problems}

    js = render_js(spec)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
        fh.write(js)
        js_path = fh.name

    try:
        # 会话 id 从启动输出里取，随后立即在同一 shell 内 invoke
        cmd = (
            f'S=$( {lceda} open --headless true 2>/dev/null '
            f'| grep -v node_bindings '
            f'| python -c "import sys,json;print(json.loads(sys.stdin.read())[\'value\'][\'sessionId\'])" ) '
            f'&& {lceda} invoke --session "$S" --ext-uuid eda --code "$(cat {shquote(js_path)})" '
            f'2>&1 | grep -v node_bindings | head -c 20000'
        )
        out = subprocess.run(["bash", "-lc", cmd], capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env={**os.environ, "NODE_OPTIONS": ""})
        raw = (out.stdout or "").strip()
        if not raw:
            return {"ok": False, "stage": "run", "stderr": (out.stderr or "")[-800:]}
        try:
            parsed = json.loads(raw.splitlines()[-1])
        except json.JSONDecodeError:
            return {"ok": False, "stage": "parse", "raw": raw[-800:]}
        return parsed
    finally:
        os.unlink(js_path)


def shquote(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"

# DRC 规则名 → 中文说明。只映射实测见过的，其余原样保留，避免臆造。
_DRC_RULE_CN = {
    "CHECKFLOATPIN": "引脚悬空",
    "CHECKPINNOCONNECT": "引脚未连接",
    "CHECKNETSHORTCIRCUIT": "网络短路",
    "CHECKDUPLICATEDESIGNATOR": "位号重复",
}


def summarize_drc(violations: Any) -> list[str]:
    """把 DRC 返回值转成可读条目。

    实测 `sch_Drc.check(true, false, true)` 返回的是违例数组而非布尔：
        [{"type":"warn","rule":"CHECKFLOATPIN",
          "primitives":[{"designator":"U1","name":"4"}]}]
    未接入 DRC 或接口变更时可能返回 bool，这里一并兼容。
    """
    if violations is True:
        return []
    if violations is False or violations is None:
        return ["DRC 未通过（未返回明细）"]
    if not isinstance(violations, list):
        return [f"DRC 返回了无法识别的结果：{violations!r}"]

    out: list[str] = []
    for item in violations:
        if not isinstance(item, dict):
            out.append(str(item))
            continue
        rule = str(item.get("rule") or "")
        cn = _DRC_RULE_CN.get(rule, rule or "未知规则")
        level = str(item.get("type") or "")
        pins = []
        for pr in (item.get("primitives") or []):
            if isinstance(pr, dict):
                des = pr.get("designator") or ""
                pin = pr.get("name") or pr.get("pinNumber") or ""
                pins.append(f"{des}.{pin}" if pin else str(des))
        out.append(f"[{level}] {cn}：{', '.join(pins) if pins else '位置未知'}")
    return out


def resolve_allow_float(allow_float: list[str] | None, pins: dict | None) -> set[str]:
    """把白名单里的「位号.引脚名」解析成「位号.引脚号」。

    DRC 报的是引脚号（U1.6），而设计里写的是功能名（U1.NC）；
    这里用运行时读到的引脚索引做转换，保持连接表可读。
    """
    out: set[str] = set()
    for item in (allow_float or []):
        if not isinstance(item, str) or "." not in item:
            continue
        rec = (pins or {}).get(item)
        if isinstance(rec, dict) and rec.get("num"):
            out.add(item.split(".", 1)[0] + "." + str(rec["num"]))
        else:
            out.add(item)      # 已经是引脚号，或查不到就原样保留
    return out


def filter_drc(violations: Any, allow_float: list[str] | None = None,
               pins: dict | None = None) -> list[str]:
    """过滤掉设计意图内的悬空告警。

    例：MT3608 的 NC 引脚按规格就该悬空，DRC 会报 CHECKFLOATPIN。
    这类告警不是缺陷，留着会淹没真正的问题。
    """
    readable = summarize_drc(violations)
    if not allow_float:
        return readable
    allowed = resolve_allow_float(allow_float, pins)
    out: list[str] = []
    for line in readable:
        if "引脚悬空" in line and any(p in line for p in allowed):
            continue
        out.append(line)
    return out
