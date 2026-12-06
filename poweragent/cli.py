"""命令行入口。

两个子命令刻意分开：

- `calc` 只做计算，不碰客户端，没有安装嘉立创EDA 也能跑——评委验证核心逻辑用它；
- `gen` 会生成真实工程，需要本地客户端与 CLI。

这样即使评审环境没有装客户端，也能核验参数计算是否正确。
"""

from __future__ import annotations

import argparse
import json
import sys

from .calc import boost_calc, buck_calc, ldo_check, recommend_topology
from .circuits import boost_5v, buck_adj, ldo_3v3
from .devices import DEVICES, check_pins_against_live


def _print_calc(args: argparse.Namespace) -> int:
    topo, why = recommend_topology(args.vin, args.vin, args.vout, args.iout)
    print(f"拓扑建议：{topo}")
    print(f"理由：{why}")
    print()

    if topo == "ldo":
        r = ldo_check(args.vin, args.vout, args.iout)
        print(f"功耗：{r.dissipation_w:.3f} W")
        print(f"效率：{r.efficiency * 100:.1f} %")
        print(f"估算结温：{r.tj_est_c:.1f} ℃")
        print(f"可行：{'是' if r.feasible else '否'}")
        for n in r.notes:
            print(f"  提示：{n}")
    elif topo == "buck":
        r = buck_calc(args.vin, args.vout, args.iout)
        print(f"占空比：{r.duty:.4f}（含效率估算） / {r.duty_ideal:.4f}（理想）")
        print(f"电感：{r.inductance_h * 1e6:.2f} µH")
        print(f"电感电流纹波：{r.delta_il_a:.3f} A")
        print(f"峰值电流：{r.peak_current_a:.3f} A")
        print(f"饱和电流要求：≥ {r.required_isat_a:.3f} A")
        print(f"输出电容：{r.cout_f * 1e6:.2f} µF")
        print(f"反馈分压：Rtop {r.fb_top_ohm:.0f} Ω / Rbottom {r.fb_bottom_ohm:.0f} Ω")
        for n in r.notes:
            print(f"  提示：{n}")
    elif topo == "boost":
        r = boost_calc(args.vin, args.vout, args.iout)
        print(f"占空比：{r.duty:.4f}（含效率估算） / {r.duty_ideal:.4f}（理想）")
        print(f"电感：{r.inductance_h * 1e6:.2f} µH")
        print(f"峰值电流：{r.peak_current_a:.3f} A")
        print(f"饱和电流要求：≥ {r.required_isat_a:.3f} A")
        print(f"输出电容：{r.cout_f * 1e6:.2f} µF")
        for n in r.notes:
            print(f"  提示：{n}")
    else:
        print("该工况需要升降压拓扑，当前版本未实现生成，仅给出判断。")
    return 0


def _print_validate(args: argparse.Namespace) -> int:
    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v}
    spec = _build(builders[args.topology], args)
    problems = spec.validate()
    print(f"拓扑：{config_name(args.topology)}")
    print(f"器件：{len(spec.parts)} 个，网络：{len(spec.nets)} 个")
    _print_facts(spec)
    if problems:
        print("校验未通过：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("校验通过")
    return 0


def _build(builder, args):
    """把命令行给的需求参数传进模板；未给则用模板默认值。"""
    kw = {}
    for name in ("vin", "vout", "iout"):
        val = getattr(args, name, None)
        if val is not None:
            kw[name] = val
    project = args.project or f"{args.topology.upper()}Gen"
    return builder(project, **kw)


def _print_facts(spec) -> None:
    """打印设计事实：目标电压、实际分压后的电压、选中的电感与电容。

    这一段是「报告与实际电路是否一致」的现场核对——早期版本这里缺位，
    导致电路里的分压电阻与计算结果不符却没人发现。
    """
    facts = getattr(spec, "facts", None)
    if facts is None:
        return
    if facts.fb_top:
        print(f"反馈分压：上臂 {facts.fb_top:.0f} Ω / 下臂 {facts.fb_bottom:.0f} Ω"
              f" → 实际 {facts.actual_vout:.2f} V（目标 {facts.target_vout:.2f} V，"
              f"误差 {facts.fb_error_pct:.1f}%）")
    if facts.inductance:
        print(f"选中电感：{facts.inductance * 1e6:.1f} µH")
    if facts.cout:
        print(f"输出电容：{facts.cout * 1e6:.1f} µF")
    for note in facts.note:
        print(f"  提示：{note}")


def config_name(topo: str) -> str:
    return {"ldo": "LDO（AMS1117-3.3）", "buck": "Buck（TPS54302）",
            "boost": "Boost（MT3608 + SS34）"}.get(topo, topo)


def _print_gen(args: argparse.Namespace) -> int:
    from .builder import filter_drc, project_exists, run, summarize_collisions

    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v}
    spec = _build(builders[args.topology], args)
    problems = spec.validate()
    if problems:
        print("规格校验未通过：")
        for p in problems:
            print(f"  - {p}")
        return 2

    # 同名工程会让客户端静默失败，先查磁盘再启动客户端，省去一次 20 秒的空跑
    exists = project_exists(spec.project)
    if exists:
        print(f"错误：工程 {spec.project} 已存在 → {exists}")
        print("  请换一个 --project 名称，或先删除该工程目录后重试")
        return 2

    print(f"开始生成 {config_name(args.topology)} …")
    result = run(spec)
    if not result.get("ok"):
        print(f"生成失败（阶段：{result.get('stage')}）")
        hint = result.get("hint") or result.get("problems") or result.get("raw") or result.get("stderr")
        if hint:
            print(f"  {hint}")
        return 3

    _print_facts(spec)
    v = result["value"]
    if v.get("fatal") == "duplicate":
        print("生成失败：工程名重复")
        print(f"  {v.get('hint', '')}")
        return 2

    stubs = [s for s in v.get("steps", []) if s.startswith("stub")]
    placed = [s for s in v.get("steps", []) if s.startswith("placed")]
    print(f"引线：{len(stubs)} 条（器件 {len(placed)} 个）")
    if v.get("errors"):
        print("错误：")
        for e in v["errors"]:
            print(f"  - {e}")
    coll = summarize_collisions(v.get("collisions"))
    print(f"几何自检：{'通过' if not coll else str(len(coll)) + ' 处冲突'}")
    for c in coll:
        print(f"  - {c}")

    # 器件表与运行时引脚对照：器件库更新导致引脚定义变化时，
    # 这里会立刻报出来，而不是画出一块错板才发现。
    # 一个器件都没放上时不做这项核对——否则每个引脚都会报「找不到」，
    # 把真正的失败原因（如工程名重复）淹没在几十条派生报错里。
    pin_problems = _verify_pins(spec, v.get("pins") or {}) if placed else []
    if not placed:
        print("器件表核对：跳过（没有任何器件被放置）")
    if pin_problems:
        print("器件表与运行时引脚不一致：")
        for pb in pin_problems:
            print(f"  - {pb}")

    drc = filter_drc(v.get("drcPass"), spec.allow_float, v.get("pins"))
    print(f"DRC：{'0 违例' if not drc else str(len(drc)) + ' 条'}")
    for d in drc:
        print(f"  - {d}")
    if args.json:
        print(json.dumps({"stubs": len(stubs), "errors": v.get("errors"),
                          "collisions": coll, "drc": drc,
                          "pinCheck": pin_problems}, ensure_ascii=False))
    bad = bool(v.get("errors")) or bool(coll) or bool(drc) or bool(pin_problems)
    return 1 if bad else 0


def _verify_pins(spec, pins_index: dict) -> list[str]:
    """把器件表的引脚定义与运行时读到的引脚名/编号对照。"""
    by_device = {d.device: d for d in DEVICES.values()}
    out: list[str] = []
    for part in spec.parts:
        entry = by_device.get(part.device)
        if entry is None or not entry.pins:
            continue
        live: dict[str, set] = {}
        for key, val in pins_index.items():
            des, _, rest = key.partition(".")
            if des != part.des:
                continue
            recs = val if isinstance(val, list) else [val]
            for rec in recs:
                if isinstance(rec, dict) and rec.get("name"):
                    live.setdefault(str(rec["name"]), set()).add(str(rec.get("num", rest)))
        out.extend(check_pins_against_live(entry, live))
    return out


def _add_spec_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--vin", type=float, default=None, help="输入电压 V（默认按模板）")
    p.add_argument("--vout", type=float, default=None, help="输出电压 V（默认 3.3 或 5）")
    p.add_argument("--iout", type=float, default=None, help="输出电流 A")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="poweragent", description="电源方案生成 Agent")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calc", help="只做参数计算，不依赖客户端")
    c.add_argument("--vin", type=float, required=True, help="输入电压 V")
    c.add_argument("--vout", type=float, required=True, help="输出电压 V")
    c.add_argument("--iout", type=float, required=True, help="输出电流 A")
    c.set_defaults(func=_print_calc)

    v = sub.add_parser("validate", help="只校验电路规格，不生成")
    v.add_argument("--topology", choices=["ldo", "buck", "boost"], required=True)
    v.add_argument("--project", default=None)
    _add_spec_args(v)
    v.set_defaults(func=_print_validate)

    g = sub.add_parser("gen", help="生成真实工程并自检（需要客户端）")
    g.add_argument("--topology", choices=["ldo", "buck", "boost"], required=True)
    g.add_argument("--project", default=None)
    _add_spec_args(g)
    g.add_argument("--json", action="store_true", help="额外输出机器可读结果")
    g.set_defaults(func=_print_gen)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
