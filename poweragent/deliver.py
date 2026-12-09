"""一条命令产出完整交付：工程 + BOM + 制造交接单 + 封存清单 + 体检报告。

串起已有四段：算参数 → 校规格 → 生成工程 → 制造资料，最后合成一份可交付的报告。
"""

from __future__ import annotations

import io
import json
import os
from datetime import date
from typing import Any

from . import builder, fab
from .circuits import boost_5v, buck_adj, ldo_3v3, power_board

BUILDERS = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v, "board": power_board}


def _spec(topology: str, project: str, vin: float, **kw: Any) -> Any:
    fn = BUILDERS[topology]
    if topology == "board":
        return fn(project, vin)
    return fn(project, **kw)


def _calc_section(spec: Any) -> list[str]:
    """从 spec.facts 里取计算结论，写成报告段。"""
    f = spec.facts
    lines = ["## 一、参数计算", ""]
    if not f:
        return lines + ["（该拓扑没有附带计算事实）", ""]
    lines += [
        "| 项 | 值 |", "|---|---|",
        f"| 目标输出电压 | {f.target_vout:.2f} V |",
        f"| 分压回算电压 | {f.actual_vout:.2f} V |",
        f"| 相对误差 | {abs(f.actual_vout / f.target_vout - 1) * 100:.1f} % |",
        f"| 反馈上臂 | {f.fb_top:.0f} Ω |",
        f"| 反馈下臂 | {f.fb_bottom:.0f} Ω |",
        f"| 电感 | {f.inductance * 1e6:.1f} µH |",
        f"| 输出电容 | {f.cout * 1e6:.1f} µF |",
        "",
    ]
    for note in ([f.note] if f.note else []):
        lines.append(f"- {note}")
    lines.append("")
    return lines


def _spec_section(spec: Any) -> list[str]:
    lines = ["## 二、电路构成", "", "| 位号 | 器件 | 位置 |", "|---|---|---|"]
    for p in spec.parts:
        lines.append(f"| {p.des} | {p.device} | ({p.x:.0f}, {p.y:.0f}) |")
    lines += ["", f"网络 {len(spec.nets)} 个：" + "、".join(n.name for n in spec.nets), ""]
    return lines


def _gen_section(result: dict[str, Any]) -> list[str]:
    lines = ["## 三、工程生成", ""]
    if not result:
        return lines + ["（未执行生成）", ""]
    if not result.get("ok", True):
        lines += [f"**生成失败**：{result.get('hint') or result.get('stage')}", ""]
        return lines
    v = result.get("value") or {}
    lines += [
        "| 项 | 值 |", "|---|---|",
        f"| 器件数 | {len((v.get('pins') or {}).keys()) and len({k.split('.')[0] for k in (v.get('pins') or {})})} |",
        f"| 引线条数 | {len([x for x in (v.get('steps') or []) if x.startswith(('stub', 'link'))])} |",
        f"| 几何自检 | {'通过' if not v.get('collisions') else '未通过'} |",
        f"| DRC | {len(v.get('drc') or [])} 条 |",
        f"| 保存 | {'是' if v.get('saved') else '否'} |",
        "",
    ]
    if v.get("pcb"):
        lines.append(f"- PCB：{v['pcb']}")
    return lines


def _fab_section(fab_res: dict[str, Any]) -> list[str]:
    lines = ["## 四、制造资料", "", "| 项 | 值 | 判定 | 依据 |", "|---|---|---|---|"]
    for c in fab_res["checks"]:
        lines.append(f"| {c['项']} | {c['值']} | {c['判定']} | {c['依据']} |")
    blocked = [c for c in fab_res["checks"] if c["判定"] == "BLOCKED"]
    lines += ["", f"待确认 {len(blocked)} 项" + ("：" + "、".join(c["项"] for c in blocked) if blocked else ""), ""]
    return lines


def _manifest_section(man: dict[str, Any]) -> list[str]:
    lines = ["## 五、交付文件", "", "| 文件 | 字节 | sha256 前 16 位 |", "|---|---|---|"]
    for f in man["files"]:
        if f.get("exists") is False:
            lines.append(f"| {f['file']} | 缺失 | - |")
        else:
            lines.append(f"| {f['file']} | {f['bytes']} | {f['sha256'][:16]} |")
    lines.append("")
    return lines


def deliver(topology: str, project: str, out_dir: str, vin: float = 12.0,
            do_gen: bool = True, **opts: Any) -> dict[str, Any]:
    """跑完整交付链，返回产出文件与报告摘要。"""
    os.makedirs(out_dir, exist_ok=True)
    spec = _spec(topology, project, vin)

    gen_result: dict[str, Any] = {}
    if do_gen:
        gen_result = builder.run(spec)

    fab_opts = {
        "layers": opts.get("layers", 2), "thickness": opts.get("thickness", 1.6),
        "copper_oz": opts.get("copper_oz", 1.0), "qty": opts.get("qty", 10),
        "surface": opts.get("surface", "无铅喷锡"), "solder_mask": opts.get("solder_mask", "绿色"),
        "line_width": opts.get("line_width"), "line_spacing": opts.get("line_spacing"),
        "hole_diameter": opts.get("hole_diameter"), "hole_to_edge": opts.get("hole_to_edge"),
        "pad_to_edge": opts.get("pad_to_edge"), "solder_mask_bridge": opts.get("solder_mask_bridge"),
        "board_thickness": opts.get("thickness", 1.6),
    }
    fab_res = fab.export(spec, out_dir, fab_opts)
    man = json.load(io.open(fab_res["manifest"], encoding="utf-8"))

    report = [f"# {project} 交付报告", "", f"生成日期：{date.today().isoformat()}", ""]
    report += _calc_section(spec)
    report += _spec_section(spec)
    report += _gen_section(gen_result)
    report += _fab_section(fab_res)
    report += _manifest_section(man)
    report += ["---", "", "> 本报告由 poweragent 自动生成；数字全部来自计算与实测输出，未做人工润色。", ""]
    report_path = os.path.join(out_dir, "report.md")
    io.open(report_path, "w", encoding="utf-8").write("\n".join(report))

    return {
        "report": report_path, "bom": fab_res["bom"], "note": fab_res["note"],
        "manifest": fab_res["manifest"], "gen": gen_result,
        "blocked": sum(1 for c in fab_res["checks"] if c["判定"] == "BLOCKED"),
    }
