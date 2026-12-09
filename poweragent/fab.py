"""制造资料：BOM、制造交接单、工艺规则检查、封存清单。

对应「设计 → 投板」后半段：原理图生成之后，还要能交出板厂和贴片厂认的资料。
规则数值来自嘉立创公开工艺能力（国内站），每条带来源，缺证据时判 BLOCKED，不猜。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

# (极限, 建议, 说明)；单位 mm。数值来源：嘉立创工艺能力页（国内站）2026-12 抓取
RULES: dict[str, tuple[float, float, str]] = {
    "line_width": (0.10, 0.15, "最小线宽"),
    "line_spacing": (0.10, 0.15, "最小线距"),
    "hole_diameter": (0.20, 0.30, "最小成品孔径"),
    "hole_to_edge": (0.30, 0.50, "孔到板边距离"),
    "pad_to_edge": (0.30, 0.50, "焊盘到板边距离"),
    "solder_mask_bridge": (0.10, 0.15, "阻焊桥宽度"),
    "board_thickness": (0.60, 1.60, "板厚（常见 1.6）"),
}

# 器件 → 封装。取不到的写 None，BOM 里标「待核对」，不编造
FOOTPRINTS: dict[str, Optional[str]] = {
    "TPS54302DDCR_C316459": "TSOT-23-6",
    "AMS1117-3.3_C6186": "SOT-223",
    "SS34": "SMA",
}


@dataclass
class BomRow:
    designator: str
    device: str
    footprint: str
    qty: int
    note: str = ""


def build_bom(spec: Any) -> list[BomRow]:
    """按位号聚合成 BOM 行；同一器件多颗合并计数。"""
    grouped: dict[tuple[str, str], list[str]] = {}
    for p in spec.parts:
        fp = FOOTPRINTS.get(p.device) or "待核对"
        grouped.setdefault((p.device, fp), []).append(p.des)
    rows: list[BomRow] = []
    for (device, fp), des_list in sorted(grouped.items(), key=lambda kv: kv[1][0]):
        rows.append(BomRow(
            designator=",".join(des_list),
            device=device,
            footprint=fp,
            qty=len(des_list),
            note="" if fp != "待核对" else "封装需人工核对",
        ))
    return rows


def write_bom(rows: list[BomRow], path: str) -> None:
    with io.open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["位号", "器件", "封装", "数量", "备注"])
        for r in rows:
            w.writerow([r.designator, r.device, r.footprint, r.qty, r.note])


def check_declared(declared: dict[str, Optional[float]]) -> list[dict[str, str]]:
    """把声明的工艺值对照规则三档判定。

    未声明的项判 BLOCKED（缺证据不得通过），不替用户填默认值。
    """
    out: list[dict[str, str]] = []
    for key, (lim, rec, label) in RULES.items():
        val = declared.get(key)
        if val is None:
            out.append({"项": label, "值": "未声明", "判定": "BLOCKED", "依据": f"极限 {lim} / 建议 {rec}"})
            continue
        if key == "board_thickness":
            verdict = "PASS" if val >= lim else "FAIL"
        else:
            verdict = "PASS" if val >= lim else "FAIL"
            if verdict == "PASS" and val < rec:
                verdict = "WARN"
        out.append({"项": label, "值": f"{val}", "判定": verdict, "依据": f"极限 {lim} / 建议 {rec}"})
    return out


def mfg_note(rows: list[BomRow], spec: Any, opts: dict[str, Any],
             checks: list[dict[str, str]]) -> str:
    name = getattr(spec, "project", "board")
    lines = [f"# 制造交接单 · {name}", "", f"生成日期：{date.today().isoformat()}", ""]
    lines += ["## 叠层与工艺", ""]
    lines.append(f"- 层数：{opts.get('layers', 2)}")
    lines.append(f"- 板厚：{opts.get('thickness', 1.6)} mm")
    lines.append(f"- 外层铜厚：{opts.get('copper_oz', 1.0)} oz")
    lines.append(f"- 阻焊：{opts.get('solder_mask', '绿色')}")
    lines.append(f"- 表面处理：{opts.get('surface', '无铅喷锡')}")
    lines.append(f"- 数量：{opts.get('qty', 10)} 片")
    lines += ["", "## BOM 摘要", "", "| 位号 | 器件 | 封装 | 数量 |", "|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r.designator} | {r.device} | {r.footprint} | {r.qty} |")
    lines += ["", "## 工艺规则核对", "", "| 项 | 值 | 判定 | 依据 |", "|---|---|---|---|"]
    for c in checks:
        lines.append(f"| {c['项']} | {c['值']} | {c['判定']} | {c['依据']} |")
    blocked = [c for c in checks if c["判定"] == "BLOCKED"]
    lines += ["", "## 待确认项", ""]
    if blocked:
        for c in blocked:
            lines.append(f"- {c['项']}：未声明，板厂需按 EQ 确认")
    else:
        lines.append("- 无")
    lines += ["", "> 本单不含下单与上传动作；Gerber / 贴片坐标需在客户端导出后一并核对。", ""]
    return "\n".join(lines)


def manifest(files: list[str]) -> dict[str, Any]:
    """封存清单：每个文件一条 sha256，用于事后核对交付物没被替换。"""
    items = []
    for f in files:
        if not os.path.isfile(f):
            items.append({"file": os.path.basename(f), "exists": False})
            continue
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        items.append({"file": os.path.basename(f), "bytes": os.path.getsize(f),
                      "sha256": h.hexdigest()})
    return {"generated": date.today().isoformat(), "files": items}


def export(spec: Any, out_dir: str, opts: dict[str, Any]) -> dict[str, Any]:
    """一次性产出 BOM、制造单、封存清单。"""
    os.makedirs(out_dir, exist_ok=True)
    rows = build_bom(spec)
    bom_path = os.path.join(out_dir, "bom.csv")
    write_bom(rows, bom_path)
    declared = {k: opts.get(k) for k in RULES}
    checks = check_declared(declared)
    note_path = os.path.join(out_dir, "mfg-note.md")
    io.open(note_path, "w", encoding="utf-8").write(mfg_note(rows, spec, opts, checks))
    man_path = os.path.join(out_dir, "release.json")
    man = manifest([bom_path, note_path])
    io.open(man_path, "w", encoding="utf-8").write(json.dumps(man, ensure_ascii=False, indent=2))
    return {"bom": bom_path, "note": note_path, "manifest": man_path,
            "rows": len(rows), "checks": checks}
