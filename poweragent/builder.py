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
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Optional


# 项目名会成为客户端侧的目录名，限定 ASCII 以免中文在 shell / 路径环节出编码问题。
# 注意 `str.isalnum()` 对中文返回 True，不能用它做这个判断。
_PROJECT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")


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
    # 需要画成实线的引脚对：[[a, b], ...]。两端会被一条直线（或 L 形折线）连起来，
    # 这些引脚不再单独拉短桩。同一网络里没列进 links 的引脚仍按短桩 + 网络名处理。
    links: list[list[str]] = field(default_factory=list)


@dataclass
class Spec:
    project: str
    parts: list[Part] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    stub: float = 15.0      # 每个引脚引线长度（单位 10mil），不能太长以免撞到相邻引脚
    drc: bool = True        # 生成后跑一次原理图 DRC
    allow_float: list[str] = field(default_factory=list)  # 设计上就该悬空的引脚，如 NC
    facts: Any = None       # 由 circuits 填入的设计事实，仅用于报告
    notes: list[tuple[float, float, str]] = field(default_factory=list)  # 图面文字标注
    pcb: bool = False       # 是否顺带建 PCB 并导入（会多花数十秒，逼近 invoke 预算）

    def validate(self) -> list[str]:
        """生成前自检，返回问题列表。空列表表示可生成。"""
        problems: list[str] = []
        if not self.project or not self.project.strip():
            problems.append("项目名不能为空")
        elif not _PROJECT_NAME_RE.fullmatch(self.project):
            problems.append(f"项目名只允许 ASCII 字母、数字、下划线、连字符：{self.project!r}")
        if not self.parts:
            problems.append("没有任何器件")
        if not self.nets:
            problems.append("没有任何网络")
        if not isinstance(self.stub, (int, float)) or not 0 < self.stub <= 50:
            problems.append(f"引线长度应在 (0, 50] 区间，收到 {self.stub!r}")
        des_set = {p.des for p in self.parts}
        if len(des_set) != len(self.parts):
            problems.append("位号重复")
        for p in self.parts:
            if not p.des or not p.device:
                problems.append(f"器件信息不完整：{p}")
            if not all(isinstance(v, (int, float)) for v in (p.x, p.y)):
                problems.append(f"器件 {p.des} 坐标不是数值：({p.x!r}, {p.y!r})")
        # 器件过近时引线（长 stub）可能重叠；重叠的引线会被客户端合并进同一图元，
        # 多个网络名挤在一起就是电气短路。这里只拦明显错误，精确碰撞留给生成后自检。
        parts = list(self.parts)
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                a, b = parts[i], parts[j]
                if abs(a.x - b.x) < 2 * self.stub and abs(a.y - b.y) < 2 * self.stub:
                    problems.append(f"器件 {a.des} 与 {b.des} 距离过近（{a.x},{a.y} / {b.x},{b.y}）")
        pin_owner: dict[str, str] = {}
        for n in self.nets:
            if not n.name or not n.name.strip():
                problems.append("网络名不能为空")
            elif any(ch in n.name for ch in " ;\t"):
                problems.append(f"网络名不能含空格或分号：{n.name!r}")
            for pin in n.pins:
                prev = pin_owner.get(pin)
                if prev is not None and prev != n.name:
                    problems.append(f"引脚 {pin} 被两个网络引用（{prev} 与 {n.name}），会短路")
                pin_owner[pin] = n.name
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

const projName = String(SPEC.project);
// projectName 参数不可重复（文档：仅支持 a-zA-Z0-9-）；同名时 createProject 静默返回 undefined。
// 这里给它加一个短后缀保证唯一，显示名仍是 SPEC.project。
const uniqName = projName.toLowerCase().replace(/[^a-z0-9-]/g, '') + '-' + Date.now().toString(36).slice(-4);
let proj = await eda.dmt_Project.createProject(projName, uniqName);
r.steps.push('createProject ' + uniqName + ' ret=' + typeof proj);
if (!proj) {
  await wait(800);
  proj = await eda.dmt_Project.createProject(projName, uniqName + 'b');
  r.steps.push('retry ret=' + typeof proj);
}
// 实测：同名工程已存在时 createProject 不抛错、直接返回空，随后 openProject 失败、
// 页面列表为空、全部器件放不上去——最终报一堆误导性的「引脚找不到」。
// 这里先判空并给出真正原因，避免下游连锁误报。
if (!proj) {
  // 实测：项目名是新的、磁盘上也没同名目录时，createProject 仍可能返回空
  // （目录已建好，但没回传对象）。此时按名字回查一次，避免误报「同名已存在」。
  await wait(600);
  try {
    const uuids = await eda.dmt_Project.getAllProjectsUuid();
    for (const u of (uuids || [])) {
      try {
        const info = await eda.dmt_Project.getProjectInfo(u);
        const nm = info && (info.name || info.friendlyName);
        if (nm === SPEC.project) { proj = u; r.steps.push('createProject 回查命中'); break; }
      } catch (e) { }
    }
  } catch (e) { r.steps.push('回查失败: ' + e); }
}
if (!proj) {
  return { steps: r.steps.concat(['EARLY: proj=' + String(proj)]), pins: {}, errors: [], collisions: [], saved: false, fatal: 'duplicate',
           hint: '工程创建失败：同名工程已存在或客户端拒绝创建（project=' + SPEC.project + '）' };
}
await wait(400);
await eda.dmt_Project.openProject(proj);
await wait(1500);
const board = await eda.dmt_Board.createBoard();
const sch = await eda.dmt_Schematic.createSchematic(board);
// PCB 必须在放器件之前就建好：create() 的 addIntoPcb 只是给器件打「要进 PCB」的标记，
// 板上没有 PCB 文档时这个标记无处落地，事后 importChanges 也导不起来（实测 0 个器件）
let pcbDoc = null;
if (SPEC.pcb) {
  try {
    pcbDoc = await eda.dmt_Pcb.createPcb();
    r.steps.push('createPcb');
  } catch (e) { r.errors.push('createPcb: ' + e); }
}
await wait(700);
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
if (!pages || !pages.length) {
  // 没有原理图页时后续 openDocument 会抛错，整个脚本失败且只报一句空话，
  // 这里直接返回结构化错误，方便上层给出可读原因
  return { steps: [], pins: {}, errors: ['工程创建后没有原理图页'], collisions: [], saved: false };
}
await eda.dmt_EditorControl.openDocument(pages[0].uuid);
await wait(600);

// 1) 放置器件并建立「位号.引脚号 → 绝对坐标」索引
for (const p of SPEC.parts) {
  try {
    const hits = await eda.lib_Device.search(p.device, undefined, undefined, undefined, 5, 1);
    if (!hits || !hits.length) { r.errors.push('器件未找到: ' + p.device); continue; }
    const hit = hits.find(x => x.name === p.device) || hits[0];
    // 第 4 个参数传封装名：device 自带 footprintName，不传则原理图器件 Footprints 为空，
    // 后续 importChanges 到 PCB 时一个器件都导不过去（实测）
    const c = await eda.sch_PrimitiveComponent.create(hit, p.x, p.y, hit.footprintName, p.rot, false, true, true);
    if (p.des) {
      // 位号设置失败不能吞掉：后续 DRC 按真实位号报告，脚本按期望位号索引，
      // 两者不一致时悬空白名单会失效，必须让上层看到
      try { await eda.sch_PrimitiveComponent.modify(c.primitiveId, { designator: p.des }); }
      catch (e) { r.errors.push('位号设置失败 ' + p.des + ': ' + e); }
      // 关联封装：attrs 里的 Footprints 为空时，importChanges 导不进 PCB
      if (hit.footprintName) {
        try {
          await eda.sch_PrimitiveComponent.modify(c.primitiveId, { Footprints: [hit.footprintName] });
          r.steps.push('fp ' + p.des + ' ' + hit.footprintName);
        } catch (e) {
          try {
            await eda.sch_PrimitiveComponent.modify(c.primitiveId, { footprint: hit.footprintName });
            r.steps.push('fp2 ' + p.des + ' ' + hit.footprintName);
          } catch (e2) { r.errors.push('封装关联失败 ' + p.des + ': ' + e + ' / ' + e2); }
        }
      }
    }
    const pinList = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
    for (const pin of (pinList || [])) {
      const rec = { x: pin.x, y: pin.y, rot: pin.rotation, name: pin.pinName, num: String(pin.pinNumber) };
      r.pins[p.des + '.' + pin.pinNumber] = rec;
      // 按功能名建索引，值是数组：同一功能可能有多个引脚。
      // 实测 AMS1117 的 2 脚与 4 脚 pinName 都是 VOUT，若只存一个，
      // 另一个引脚就永远连不上，表现为 DRC 报悬空。
      // pinName 与编号相同时（无源器件常是 "1"/"2"）不再建名索引，
      // 否则会覆盖按号索引、把对象当数组 push 而报错
      if (pin.pinName && String(pin.pinName) !== String(pin.pinNumber)) {
        const nk = p.des + '.' + pin.pinName;
        if (!r.pins[nk]) r.pins[nk] = [];
        r.pins[nk].push(rec);
      }
    }
    r.steps.push('placed ' + p.des + ' pins=' + (pinList || []).length);
  } catch (e) {
    r.errors.push('放置失败 ' + p.des + ': ' + e);
  }
}
await wait(600);

// 2) 连线采用「短线 + 网络名」而非长线互连
//    实测教训：长线会把多个网络合并进同一个 WIRE 图元，网络名全挂在一个图元上，
//    结果 VIN/GND/VOUT 电气上被短接。原理图的标准做法是每个引脚拉一小段引线并标网络名，
//    同名网络靠名字隐式连通，这样各网络图元独立，不会合并。
const segs = [];
for (const n of SPEC.nets) {
  // 先画实线连接：两端都是引脚，走直角折线，视觉上就是电路图的连线
  const linked = new Set();
  for (const lk of (n.links || [])) {
    const pa = r.pins[lk[0]], pb = r.pins[lk[1]];
    const a = Array.isArray(pa) ? pa[0] : pa;
    const b = Array.isArray(pb) ? pb[0] : pb;
    if (!a || !b) { r.errors.push('link 引脚缺失: ' + lk.join('-')); continue; }
    const pts = [];
    if (Math.abs(a.y - b.y) < 0.6 || Math.abs(a.x - b.x) < 0.6) {
      pts.push([a.x, a.y, b.x, b.y]);
    } else {
      pts.push([a.x, a.y, b.x, a.y]);
      pts.push([b.x, a.y, b.x, b.y]);
    }
    try {
      await eda.sch_PrimitiveWire.create(pts, n.name);
      for (const s of pts) segs.push({ net: n.name, pin: lk[0], x1: s[0], y1: s[1], x2: s[2], y2: s[3], linked: true });
      linked.add(lk[0]); linked.add(lk[1]);
      r.steps.push('link ' + n.name + ' ' + lk.join('-'));
    } catch (e) {
      r.errors.push('连线失败 ' + n.name + ' ' + lk.join('-') + ': ' + e);
    }
  }
  for (const k of n.pins) {
    if (linked.has(k)) continue;
    const raw = r.pins[k];
    if (!raw) { r.errors.push('引脚坐标缺失: ' + k); continue; }
    const list = Array.isArray(raw) ? raw : [raw];
    for (const p of list) {
      try {
        // 实测本器件库的引脚朝向只有 0（朝右）与 180（朝左）。遇到其它朝向时，
        // 水平引出会穿进器件本体或压到相邻引脚，此时明确报错而不是画一条几何错误的线。
        if (p.rot !== 0 && p.rot !== 180) {
          r.errors.push('引脚朝向 ' + p.rot + ' 未支持（目前仅支持 0/180 水平引出）: ' + k);
          continue;
        }
        // 引脚朝向决定引线方向：rot 180 表示引脚在器件左侧，必须向左引出，
        // 否则引线会穿进器件本体
        const dir = (p.rot === 180) ? -1 : 1;
        const ex = p.x + dir * SPEC.stub;
        await eda.sch_PrimitiveWire.create([[p.x, p.y, ex, p.y]], n.name);
        r.steps.push('stub ' + n.name + ' @' + k + (p.num ? '#' + p.num : '') + ' dir=' + dir);
        segs.push({ net: n.name, pin: k, x1: p.x, y1: p.y, x2: ex, y2: p.y });
      } catch (e) {
        r.errors.push('引线失败 ' + n.name + ' @' + k + ': ' + e);
      }
    }
  }
}
await wait(600);
// 图面标注：标题、副标题、功能区块名。坐标参数顺序实测为 (x, y, 文本, 旋转角)。
for (const nt of (SPEC.notes || [])) {
  try {
    // 实测签名是 (x, y, 文本, 旋转角)；传第 5 个参数会让调用返回空，
    // 字号留客户端默认值
    await eda.sch_PrimitiveText.create(nt[0], nt[1], nt[2], 0);
    r.steps.push('note ' + nt[2].slice(0, 12));
  } catch (e) {
    r.errors.push('标注失败 ' + nt[2].slice(0, 12) + ': ' + e);
  }
}
await wait(600);
try { await eda.sch_Document.save(); r.saved = true; } catch(e) { r.errors.push('保存失败: ' + e); }
// 几何自检：不同网络若共用端点或落在同一引脚上，客户端会把这些引线算作相连，
// 结果是网络被合并（电气短路），而 DRC 未必报错。
const coll = [];
const key = (x, y) => x + ',' + y;
const owners = {};
for (const g of segs) {
  for (const pt of [key(g.x1, g.y1), key(g.x2, g.y2)]) {
    if (!owners[pt]) owners[pt] = new Set();
    owners[pt].add(g.net);
  }
}
for (const pt in owners) {
  if (owners[pt].size > 1) coll.push('端点 ' + pt + ' 被多个网络占用: ' + Array.from(owners[pt]).join('/'));
}
// 引线终点若落在其它器件的引脚上，同样视为连通
const pinPts = {};
for (const k in r.pins) {
  const raw = r.pins[k];
  for (const q of (Array.isArray(raw) ? raw : [raw])) pinPts[key(q.x, q.y)] = k;
}
for (const g of segs) {
  const hit = pinPts[key(g.x2, g.y2)];
  // 实线连接的终点本来就落在目标引脚上，属设计意图；只对「短桩」查这个
  if (hit && !g.linked && hit.split('.')[0] !== g.pin.split('.')[0]) {
    coll.push('引线终点落在其它器件引脚 ' + hit + '（网络 ' + g.net + '）');
  }
}
// 共线重叠：两条水平引线若在同一条 y 上且区间相交，客户端会把它们并入同一图元。
// 不同网络一旦并入就是短路；只查端点相等发现不了这种「线段交叠」。
for (let i = 0; i < segs.length; i++) {
  for (let j = i + 1; j < segs.length; j++) {
    const a = segs[i], b = segs[j];
    if (a.net === b.net) continue;                    // 同网络重叠无害
    if (a.y1 !== b.y1 || a.y2 !== b.y2) continue;      // 不在同一水平线
    const amin = Math.min(a.x1, a.x2), amax = Math.max(a.x1, a.x2);
    const bmin = Math.min(b.x1, b.x2), bmax = Math.max(b.x1, b.x2);
    if (amin <= bmax && bmin <= amax) {
      coll.push('引线重叠：' + a.net + ' 与 ' + b.net + ' 在 y=' + a.y1 + ' 相交');
    }
  }
}
r.collisions = coll;
await wait(400);
if (SPEC.drc) {
  try { r.drcPass = await eda.sch_Drc.check(true, false, true); }
  catch (e) { r.drcError = String(e); }
}
// 7) PCB 同步（默认关闭：多花数十秒，容易撞上 CLI 的 60 秒 invoke 预算）
if (SPEC.pcb) try { r.schImport = String(await eda.sch_Document.importChanges()); }
catch (e) { r.schImportErr = String(e); }
await wait(3000);
try {
  await eda.dmt_Pcb.createPcb();
  await wait(600);
  const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
  r.pcbCount = (pcbs || []).length;
  // 用刚建的那个 PCB（getAllPcbsInfo 的第 0 项可能是历史遗留的空板）
  const targetUuid = (pcbDoc && (pcbDoc.uuid || pcbDoc.pcbUuid)) || (pcbs.length ? pcbs[pcbs.length - 1].uuid : null);
  r.pcbTarget = String(targetUuid);
  if (targetUuid) {
    await eda.dmt_EditorControl.openDocument(targetUuid);
    await wait(2200);
    r.pcbImport = String(await eda.pcb_Document.importChanges());
    await wait(7000);
    const comps = await eda.pcb_PrimitiveComponent.getAll();
    r.pcbComponents = (comps || []).length;
    r.pcbSample = (comps || []).slice(0, 5).map(c => c.designator || c.primitiveId);
    try { r.ratlines = (await eda.pcb_Document.getRatlines() || []).length; } catch (e) { r.ratErr = String(e); }
    try { await eda.pcb_Document.save(); r.pcbSaved = true; } catch (e) { r.pcbSaveErr = String(e); }
  }
} catch (e) { r.pcbErr = String(e); }
r.projectUuid = String(SPEC.project);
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
        "nets": [{"name": n.name, "pins": n.pins, "links": n.links} for n in spec.nets],
        "notes": [list(t) for t in spec.notes],
        "pcb": spec.pcb,
    }
    return _JS_TEMPLATE.replace("__SPEC__", json.dumps(payload, ensure_ascii=False))


def run(spec: Spec, lceda: str = "lceda-pro", timeout: int = 120) -> dict[str, Any]:
    """执行生成。脚本拆两段，因为 CLI 的单次 invoke 预算是 60 秒。

    段一：建工程 + 建板 + 建图页 + 打开图页（约 10 秒）
    段二：放器件 + 连线 + 保存 + 自检 + DRC（约 40 秒）
    两段共用同一个 headless 会话；第二段依赖第一段打开过的图页。
    """
    problems = spec.validate()
    if problems:
        return {"ok": False, "stage": "validate", "problems": problems}

    prologue, body, pcb_js = render_js_parts(spec)
    env = {**os.environ, "NODE_OPTIONS": ""}

    def open_session() -> Any:
        try:
            o = subprocess.run([lceda, "open", "--headless", "true"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=90, env=env)
        except FileNotFoundError:
            return {"ok": False, "stage": "env",
                    "hint": f"找不到命令 {lceda}；请确认嘉立创EDA CLI 已安装并在 PATH 中"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "stage": "timeout", "hint": "客户端 90 秒内没有启动"}
        except OSError as exc:
            return {"ok": False, "stage": "env", "hint": f"执行失败：{exc}"}
        raw = "\n".join(l for l in (o.stdout or "").splitlines() if "node_bindings" not in l)
        if "SESSION_NOT_FOUND" in raw or "session not found" in raw.lower():
            return {"ok": False, "stage": "session", "hint": "会话已失效，请重试一次"}
        if len(raw) >= 200000:
            return {"ok": False, "stage": "truncated", "hint": "输出超过 200KB 被截断"}
        if not raw.strip():
            return {"ok": False, "stage": "run", "stderr": (o.stderr or "")[-600:]}
        sess = extract_session(raw)
        if not sess:
            return {"ok": False, "stage": "session", "hint": "取不到 sessionId：" + raw[-200:]}
        return sess

    def invoke(sess: str, js: str) -> Any:
        try:
            p = subprocess.run([lceda, "invoke", "--session", sess, "--ext-uuid", "eda", "--code", js],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return {"ok": False, "stage": "timeout", "hint": f"单段执行超时（{timeout}s）"}
        except OSError as exc:
            return {"ok": False, "stage": "env", "hint": f"执行失败：{exc}"}
        raw = "\n".join(l for l in (p.stdout or "").splitlines() if "node_bindings" not in l).strip()
        if not raw:
            return {"ok": False, "stage": "run", "stderr": (p.stderr or "")[-600:]}
        if "SESSION_NOT_FOUND" in raw or "session not found" in raw.lower():
            return {"ok": False, "stage": "session", "hint": "会话已失效，请重试"}
        parsed = extract_json(raw)
        if parsed is None:
            return {"ok": False, "stage": "parse", "raw": raw[-600:]}
        err = parsed.get("error")
        if parsed.get("ok") is False and isinstance(err, dict):
            return {"ok": False, "stage": "invoke",
                    "hint": f"客户端拒绝了调用：{err.get('code')} — {err.get('message')}"}
        return parsed

    for attempt in (1, 2):
        sess = open_session()
        if isinstance(sess, dict):
            if attempt == 1:
                time.sleep(2.0)
                continue
            return sess
        time.sleep(2.2)
        first = invoke(sess, prologue)
        if isinstance(first, dict) and first.get("stage"):
            if first.get("stage") == "session" and attempt == 1:
                time.sleep(2.0)
                continue
            return first
        page = None
        try:
            info = json.loads(first["value"]) if isinstance(first.get("value"), str) else first.get("value") or {}
            page = info.get("page")
        except Exception:
            page = None
        if not page:
            return {"ok": False, "stage": "page",
                    "hint": "工程建出来了但没拿到原理图页；可重试一次"}
        time.sleep(0.8)
        second = invoke(sess, body)
        if isinstance(second, dict) and second.get("stage"):
            return second
        if getattr(spec, "pcb", False):
            time.sleep(0.6)
            third = invoke(sess, pcb_js)
            try:
                pcb_info = json.loads(third["value"]) if isinstance(third.get("value"), str) else third.get("value") or {}
                val = second.get("value")
                inner = json.loads(val) if isinstance(val, str) else (val or {})
                inner["pcb"] = pcb_info
                second["value"] = inner if isinstance(val, dict) or isinstance(val, str) else second.get("value")
                if isinstance(val, str):
                    second["value"] = json.dumps(inner, ensure_ascii=False)
            except Exception:
                pass
        return second
    return {"ok": False, "stage": "invoke", "hint": "两次尝试都失败"}


def extract_session(raw: str) -> Optional[str]:
    """从 open 的输出里取 sessionId。"""
    obj = extract_json(raw)
    if isinstance(obj, dict):
        v = obj.get("value")
        if isinstance(v, dict):
            sid = v.get("sessionId")
            if isinstance(sid, str) and sid:
                return sid
    return None


def extract_json(raw: str) -> Optional[dict]:
    """从命令输出里取出结果对象。

    不能只解析最后一行：CLI 可能把 JSON 格式化输出成多行（实测遇到过多行输出，
    那时 `raw.splitlines()[-1]` 会取到 `}` 而解析失败）。这里从第一个 `{` 起
    逐个尝试解码，取第一个能完整解析的对象。
    """
    decoder = json.JSONDecoder()
    found: list[dict] = []
    idx = raw.find("{")
    while idx != -1 and len(found) < 5:
        try:
            obj, _ = decoder.raw_decode(raw[idx:])
        except json.JSONDecodeError:
            idx = raw.find("{", idx + 1)
            continue
        if isinstance(obj, dict):
            found.append(obj)
        idx = raw.find("{", idx + 1)
    if not found:
        return None
    # 客户端可能先打印一段无关的对象日志；生成结果一定带 value 字段，优先取它
    for obj in found:
        if "value" in obj:
            return obj
    return found[0]


def project_root() -> str:
    """客户端存放工程的默认目录。实测 42 个工程都在这里。"""
    return os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")


def project_exists(name: str, root: str | None = None) -> str | None:
    """检查同名工程是否已存在，存在则返回其路径。

    客户端对同名工程是**静默失败**（createProject 返回空），如果不预检，
    用户只会看到「没有原理图页」和一堆引脚找不到，很难定位。
    """
    path = os.path.join(root or project_root(), name)
    return path if os.path.isdir(path) else None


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
        first = rec[0] if isinstance(rec, list) and rec else rec
        if isinstance(first, dict) and first.get("num"):
            out.add(item.split(".", 1)[0] + "." + str(first["num"]))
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
        if "引脚悬空" in line and _all_pins_listed(line, allowed):
            continue
        out.append(line)
    return out


def _all_pins_listed(line: str, allowed: set[str]) -> bool:
    """判断这条告警涉及的所有引脚是否都在白名单内。

    必须按引脚精确比较，不能用子串匹配：白名单里写了 U1.1 时，
    子串判断会把 U1.10、U1.11 的真实悬空一并滤掉（假阴性，比误报危险）。
    """
    tail = line.split("：", 1)[-1] if "：" in line else line
    pins = {p.strip() for p in tail.replace("，", ",").split(",") if p.strip()}
    if not pins:
        return False
    return pins.issubset(allowed)


def summarize_collisions(collisions: Any) -> list[str]:
    """几何碰撞结果转可读条目。空列表表示引线互不干扰。"""
    if not collisions:
        return []
    return [f"几何冲突：{c}" for c in collisions]

_PCB_JS = r"""
// 第三段：PCB 同步。单独一段是为了不挤占前两段的 60 秒预算。
const out = { steps: [] };
try {
  const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
  out.count = (pcbs || []).length;
  if (pcbs && pcbs.length) {
    await eda.dmt_EditorControl.openDocument(pcbs[pcbs.length - 1].uuid);
    await new Promise(s => setTimeout(s, 1200));
    out.import = String(await eda.pcb_Document.importChanges());
    await new Promise(s => setTimeout(s, 3500));
    const comps = await eda.pcb_PrimitiveComponent.getAll();
    out.components = (comps || []).length;
    out.sample = (comps || []).slice(0, 4).map(c => c.designator || c.primitiveId);
    try { out.ratlines = ((await eda.pcb_Document.getRatlines()) || []).length; } catch (e) { }
    await eda.pcb_Document.save();
  }
} catch (e) { out.err = String(e).slice(0, 200); }
return JSON.stringify(out);
"""


def render_js_parts(spec: Spec) -> tuple[str, str]:
    """把脚本拆成「建工程 + 建板 + 打开图页」与「放器件 + 连线 + 校验」两段。

    CLI 的 invoke 单次预算 60 秒，整段脚本（含 PCB 与多个等待）必然超时被丢弃。
    两段共用同一个 headless 会话，第二段依赖第一段打开过的图页。
    """
    full = render_js(spec)
    marker = "// 1) 放置器件"
    pos = full.index(marker)
    head_end = full.index("const projName")
    head = full[:head_end]
    prologue = (full[:pos]
                + "\nreturn JSON.stringify({ ok: true, page: (pages && pages[0] ? pages[0].uuid : null), "
                  "steps: r.steps });\n\n")
    body = head + full[pos:]
    return prologue, body, _PCB_JS
