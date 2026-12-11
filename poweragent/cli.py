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
from .circuits import boost_5v, buck_adj, ldo_3v3, power_board
from . import fab as fab_mod
from .devices import DEVICES, check_pins_against_live
from .llm import Budget, LLMError, from_env
from .nlu import RequirementError, parse_requirement
from .plan import explain_design, make_plan
from .report import render as render_report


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
        if getattr(args, "sweep", False):
            from .circuits import sweep_buck
            rows = sweep_buck(args.vin, args.vout, args.iout)
            print()
            print("开关频率扫描（同一组规格，看电感能否落到标准档）")
            print(f"{'fsw':>7} | {'L需求':>8} | {'选用':>7} | {'Isat':>6} | {'Cout':>7} | 电感料号")
            print("-" * 74)
            for row in rows:
                print(f"{row['fsw_khz']:5.0f}k | {row['l_req_uh']:6.2f}uH | {row['l_pick_uh']:5.1f}uH | "
                      f"{row['isat_a']:5.2f}A | {row['cout_pick_uf']:5.1f}uF | {row['ind_part']}")
            best = min(rows, key=lambda x: (x["l_pick_uh"] - x["l_req_uh"]))
            print("-" * 74)
            print(f"结论：{best['fsw_khz']:.0f} kHz 处电感需求与标准档最贴合"
                  f"（需求 {best['l_req_uh']:.2f} µH，选用 {best['l_pick_uh']:.1f} µH），"
                  f"再高的频率省下的电感体积换来的是开关损耗与 EMI。")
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
    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v, "board": power_board}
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
    return {"ldo": "LDO（AMS1117-3.3）", "buck": "Buck（TPS54302）", "board": "两级：Buck 5 V + LDO 3.3 V",
            "boost": "Boost（MT3608 + SS34）"}.get(topo, topo)


def _generate(spec, json_out: bool, open_after: bool = False) -> int:
    """执行生成并输出自检结果。gen 与 ask 共用这一条路径，避免两套逻辑漂移。"""
    from .builder import filter_drc, project_exists, run, summarize_collisions

    # 同名工程会让客户端静默失败，先查磁盘再启动客户端，省去一次 20 秒的空跑
    exists = project_exists(spec.project)
    if exists:
        print(f"错误：工程 {spec.project} 已存在 → {exists}")
        print("  请换一个 --project 名称，或先删除该工程目录后重试")
        return 2

    topo = spec.facts.topology if spec.facts else ""
    print(f"开始生成 {config_name(topo) if topo else spec.project} …")
    result = run(spec)
    if not result.get("ok"):
        print(f"生成失败（阶段：{result.get('stage')}）")
        hint = result.get("hint") or result.get("problems") or result.get("raw") or result.get("stderr")
        if hint:
            print(f"  {hint}")
        return 3

    v = result["value"]
    if v.get("fatal") == "duplicate":
        print("生成失败：工程名重复")
        print(f"  {v.get('hint', '')}")
        return 2

    # 引线由两类图元组成：主干实线（link）与支路短桩（stub）。
    # 之前只数 stub，导致打印的条数比 .esch2 里实际 WIRE 少（如两级板 20 对 24），
    # 对外陈述必须以两者之和为准。
    stubs = [s for s in v.get("steps", []) if s.startswith("stub")]
    links = [s for s in v.get("steps", []) if s.startswith("link")]
    placed = [s for s in v.get("steps", []) if s.startswith("placed")]
    print(f"引线：{len(stubs) + len(links)} 条"
          f"（实线 {len(links)} + 短桩 {len(stubs)}，器件 {len(placed)} 个）")
    # 封装是否真的写进器件属性，决定这份原理图能不能转到 PCB；
    # 实测落点是「Footprint」属性 + 「Convert to PCB = yes」，不是 attrs.Footprints 那一层
    fps = [s for s in v.get("steps", []) if s.startswith("fp ")]
    if fps:
        print(f"封装：{len(fps)} 个器件已写入（Footprint 属性 + Convert to PCB = yes，可导入 PCB）")
    if v.get("errors"):
        print("错误：")
        for e in v["errors"]:
            print(f"  - {e}")
    coll = summarize_collisions(v.get("collisions"))
    print(f"几何自检：{'通过' if not coll else str(len(coll)) + ' 处冲突'}")
    for c in coll:
        print(f"  - {c}")

    # 一个器件都没放上时不做引脚核对，否则每个引脚都会报「找不到」，
    # 把真正的失败原因淹没在几十条派生报错里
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
    if json_out:
        print(json.dumps({"stubs": len(stubs), "errors": v.get("errors"),
                          "collisions": coll, "drc": drc,
                          "pinCheck": pin_problems}, ensure_ascii=False))
    bad = bool(v.get("errors")) or bool(coll) or bool(drc) or bool(pin_problems)
    if open_after and not bad:
        _open_project(spec.project, layout=False)
    return 1 if bad else 0


def _open_project(project: str, layout: bool = False) -> int:
    """把工程拉进客户端并停在 PCB 页；失败只报原因，不影响已完成的生成。"""
    from .openflow import OpenFlowError, run as run_open

    try:
        log = run_open(project, do_layout=layout)
    except OpenFlowError as exc:
        print(f"\n打开工程这一步没完成：{exc}")
        return 3

    goto = log.get("goto") or {}
    docs = log.get("pcb_docs") or {}
    print()
    print(f"已在客户端打开工程：{log['project']}")
    print(f"PCB 文档：{docs.get('count')} 个（{', '.join(docs.get('names') or [])}）")
    if goto.get("ok"):
        print(f"当前停在：{goto.get('pcb')}　　板上器件：{goto.get('components')} 个")
    else:
        print(f"切换 PCB 页失败：{goto.get('err') or goto.get('why')}")
        return 3
    if layout:
        lay = log.get("layout") or {}
        print(f"布局：{lay.get('layout') or lay.get('layoutErr') or lay.get('skipped')}")
        if lay.get("route"):
            print(f"布线：{lay['route']}")
    print()
    print("下一步（只需点一次）：客户端菜单「设计 → 导入变更」→ 确认，器件就落到板上。")
    print("导入完成后重跑：python -m poweragent open --layout")
    return 0


def _print_gen(args: argparse.Namespace) -> int:
    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v, "board": power_board}
    spec = _build(builders[args.topology], args)
    problems = spec.validate()
    if problems:
        print("规格校验未通过：")
        for p in problems:
            print(f"  - {p}")
        return 2
    _print_facts(spec)
    want_open = bool(getattr(args, 'open', False) or getattr(args, 'with_pcb', False))
    return _generate(spec, args.json, open_after=want_open)


def _print_ask(args: argparse.Namespace) -> int:
    """一句话需求 → 方案。规则优先；规则判不出时才调用模型。"""
    config = None
    note = ""
    budget = Budget.load(limit_cny=args.budget)
    if not args.no_llm:
        try:
            config = from_env(args.provider, args.model)
        except LLMError as exc:
            note = str(exc)
            print("提示：未找到模型凭证，本次只用规则解析（不调用模型）")
        else:
            print(f"模型：{config.describe()}（密钥不出现在输出中）")
            print(f"额度：{budget.describe()}")

    try:
        req = parse_requirement(args.text, config, budget)
    except RequirementError as exc:
        print(f"需求解析失败：{exc}")
        if note:
            print()
            print(note)
        return 2
    except LLMError as exc:
        print(f"模型调用失败：{exc}")
        return 2

    print(f"需求：{req.summary()}（{'模型' if req.source == 'llm' else '规则'}解析）")
    for a in req.assumptions:
        print(f"  假设：{a}")

    plan = make_plan(req, project=args.project)
    print(f"拓扑：{plan.topology} — {plan.reason}")
    if not plan.ok:
        print(f"方案未成立：{plan.error}")
        if args.report:
            pathlib_write(args.report, render_report(plan, args.text))
            print(f"已写出说明：{args.report}")
        return 1

    _print_facts(plan.spec)

    explanation, stray = "", []
    if args.explain:
        if config is None:
            print("提示：未配置模型凭证，跳过设计说明（其余部分不依赖模型）")
        else:
            try:
                explanation, stray = explain_design(plan, config, budget)
            except LLMError as exc:
                print(f"设计说明生成失败（不影响方案本身）：{exc}")
            else:
                print()
                print("设计说明（模型生成）：")
                print(explanation)
                if stray:
                    print(f"  注意：其中数字 {stray} 不在计算结果内，可能是模型推断")

    if args.report:
        pathlib_write(args.report, render_report(plan, args.text, explanation, stray))
        print(f"报告已写出：{args.report}")

    if not args.no_llm and config is not None:
        print(f"额度：{budget.describe()}")
    if args.gen:
        return _generate(plan.spec, args.json)
    print("未生成工程（加 --gen 才会写入客户端）")
    return 0


def _print_cost(args: argparse.Namespace) -> int:
    budget = Budget.load(limit_cny=args.budget)
    print(f"额度：{budget.describe()}")
    print(f"单价假设：输入 ¥{budget.price_in}/M，输出 ¥{budget.price_out}/M"
          "（可用 LLM_PRICE_IN / LLM_PRICE_OUT 覆盖）")
    if budget.calls:
        avg = budget.spent_cny / budget.calls
        print(f"平均每次 ¥{avg:.4f}")
    print(f"账本文件：{budget.path}（已加入 .gitignore）")
    return 0


def pathlib_write(path: str, content: str) -> None:
    import pathlib
    target = pathlib.Path(path)
    if target.parent and not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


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
    c.add_argument("--sweep", action="store_true", help="额外扫开关频率，给出电感选型对比")
    c.set_defaults(func=_print_calc)

    v = sub.add_parser("validate", help="只校验电路规格，不生成")
    v.add_argument("--topology", choices=["ldo", "buck", "boost", "board"], required=True)
    v.add_argument("--project", default=None)
    _add_spec_args(v)
    v.set_defaults(func=_print_validate)

    g = sub.add_parser("gen", help="生成真实工程并自检（需要客户端）")
    g.add_argument("--topology", choices=["ldo", "buck", "boost", "board"], required=True)
    g.add_argument("--with-pcb", action="store_true", help="生成后打开工程并停在 PCB 页（等同 --open）")
    g.add_argument("--project", default=None)
    _add_spec_args(g)
    g.add_argument("--json", action="store_true", help="额外输出机器可读结果")
    g.add_argument("--open", action="store_true", help="生成完成后在客户端打开工程并停在 PCB 页")
    g.set_defaults(func=_print_gen)

    a = sub.add_parser("ask", help="一句话需求 → 方案（规则优先，模型兜底）")
    a.add_argument("text", help='需求，如 "输入12V，输出3.3V，2A"')
    a.add_argument("--provider", default="auto",
                   help="模型厂商：auto/deepseek/openai/moonshot/zhipu/ollama/generic")
    a.add_argument("--model", default=None, help="覆盖默认模型名")
    a.add_argument("--no-llm", action="store_true", help="只用规则解析，不调用模型")
    a.add_argument("--explain", action="store_true", help="让模型写设计说明")
    a.add_argument("--project", default="PoweredDesign", help="生成的工程名")
    a.add_argument("--report", default=None, help="把方案写成 Markdown 文件")
    a.add_argument("--gen", action="store_true", help="生成真实工程（需要客户端）")
    a.add_argument("--json", action="store_true", help="生成结果额外输出 JSON")
    a.add_argument("--budget", type=float, default=None,
                   help=f"本次额度上限（元），默认读取 LLM_BUDGET_CNY，否则 20")
    a.set_defaults(func=_print_ask)

    c = sub.add_parser("cost", help="查看模型花费账本与剩余额度")
    c.add_argument("--budget", type=float, default=None)
    c.set_defaults(func=_print_cost)

    f = sub.add_parser("fab", help="产出 BOM、制造交接单与封存清单（不需要客户端）")
    f.add_argument("--topology", choices=["ldo", "buck", "boost", "board"], required=True)
    f.add_argument("--vin", type=float, default=12.0)
    f.add_argument("--project", default="PowerBoard")
    f.add_argument("--out", default="fab_out")
    f.add_argument("--layers", type=int, default=2)
    f.add_argument("--thickness", type=float, default=1.6)
    f.add_argument("--copper-oz", dest="copper_oz", type=float, default=1.0)
    f.add_argument("--qty", type=int, default=10)
    f.add_argument("--surface", default="无铅喷锡")
    f.add_argument("--solder-mask", dest="solder_mask", default="绿色")
    for opt in ("line-width", "line-spacing", "hole-diameter", "hole-to-edge", "pad-to-edge", "solder-mask-bridge"):
        f.add_argument(f"--{opt}", dest=opt.replace("-", "_"), type=float, default=None)
    f.set_defaults(func=cmd_fab)

    b = sub.add_parser("pcb", help="通过 Bridge 写盘生成并导入 PCB（需扩展已连接）")
    b.add_argument("--topology", choices=["ldo", "buck", "boost", "board"], required=True)
    b.add_argument("--vin", type=float, default=12.0)
    b.add_argument("--project", default="BridgeBoard")
    b.add_argument("--no-pcb", dest="no_pcb", action="store_true", help="只写原理图，不导入 PCB")
    b.add_argument("--route", action="store_true", help="导入后尝试自动布局与自动布线")
    b.add_argument("--open", action="store_true", help="完成后在客户端打开工程并停在 PCB 页")
    b.set_defaults(func=cmd_pcb)

    o = sub.add_parser("open", help="在客户端打开工程并停在 PCB 页（导入变更前的一步）")
    o.add_argument("--project", default=None, help="工程名；省略则取最近修改的那个")
    o.add_argument("--layout", action="store_true", help="板上已有器件时顺带跑自动布局与布线")
    o.set_defaults(func=cmd_open)

    d = sub.add_parser("deliver", help="一条命令产出工程 + BOM + 制造单 + 封存 + 报告")
    d.add_argument("--topology", choices=["ldo", "buck", "boost", "board"], default="board")
    d.add_argument("--project", default="PowerBoard")
    d.add_argument("--out", default="release")
    d.add_argument("--vin", type=float, default=12.0)
    d.add_argument("--no-gen", dest="no_gen", action="store_true", help="跳过工程生成，只产出资料")
    d.add_argument("--layers", type=int, default=2)
    d.add_argument("--thickness", type=float, default=1.6)
    d.add_argument("--copper-oz", dest="copper_oz", type=float, default=1.0)
    d.add_argument("--qty", type=int, default=10)
    for opt in ("line-width", "line-spacing", "hole-diameter"):
        d.add_argument(f"--{opt}", dest=opt.replace("-", "_"), type=float, default=None)
    d.set_defaults(func=cmd_deliver)
    return p



def cmd_fab(args) -> int:
    """只产出制造资料，不连客户端。"""
    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v, "board": power_board}
    try:
        spec = builders[args.topology](args.project, **({"vin": args.vin} if args.topology == "board" else {}))
    except ValueError as exc:
        print(f"无法生成该拓扑：{exc}")
        return 2
    opts = {
        "layers": args.layers, "thickness": args.thickness, "copper_oz": args.copper_oz,
        "qty": args.qty, "surface": args.surface, "solder_mask": args.solder_mask,
        "line_width": args.line_width, "line_spacing": args.line_spacing,
        "hole_diameter": args.hole_diameter, "hole_to_edge": args.hole_to_edge,
        "pad_to_edge": args.pad_to_edge, "solder_mask_bridge": args.solder_mask_bridge,
        "board_thickness": args.thickness,
    }
    res = fab_mod.export(spec, args.out, opts)
    print(f"BOM：{res['rows']} 行 → {res['bom']}")
    print(f"制造交接单 → {res['note']}")
    print(f"封存清单 → {res['manifest']}")
    print()
    print(f"{'项':<18} {'判定':<8} 依据")
    print("-" * 56)
    for c in res["checks"]:
        print(f"{c['项']:<18} {c['判定']:<8} {c['依据']}")
    blocked = sum(1 for c in res["checks"] if c["判定"] == "BLOCKED")
    print()
    print(f"待确认 {blocked} 项（未声明即 BLOCKED，不替用户填默认值）")
    return 0


def cmd_open(args) -> int:
    return _open_project(args.project, layout=args.layout)


def cmd_pcb(args) -> int:
    """通过 Bridge 生成：写盘放器件（带封装）→ 导入 PCB →（可选）自动布局布线。"""
    from . import bridge
    from .pcb import PcbFlowError, build

    st = bridge.status()
    if not st["running"]:
        print("没有找到 Bridge：先双击 tools/start-bridge.bat")
        return 3
    if not st["eda_connected"]:
        print(f"Bridge 在 {st['port']} 端口运行，但客户端没连上（eda_connected: false）")
        print("到客户端扩展面板点一次「重连」，状态显示「已连接（端口 X）」后重试")
        return 3

    builders = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v, "board": power_board}
    try:
        spec = builders[args.topology](args.project, **({"vin": args.vin} if args.topology == "board" else {}))
    except ValueError as exc:
        print(f"无法生成该拓扑：{exc}")
        return 2

    try:
        log = build(spec, with_pcb=not args.no_pcb, with_route=args.route)
    except PcbFlowError as exc:
        print(f"执行中断：{exc}")
        return 3

    print(f"工程：{log['project'].get('uniq')}（{spec.project}）")
    print(f"写盘放置：{log['placed']} 个成功" + (f"，{len(log['failed'])} 个失败" if log["failed"] else ""))
    for f in log["failed"][:5]:
        print(f"  ✗ {f['des']}：{f.get('err') or f.get('why')}")
    rb = log.get("readback") or {}
    print(f"读回当前页器件数：{rb.get('count')}")
    if "pcb" in log:
        pcb_res = log["pcb"]
        print(f"PCB：{pcb_res.get('pcbs')} 个文档，导入 {pcb_res.get('import')}，器件 {pcb_res.get('components')} 个")
        if pcb_res.get("sample"):
            print(f"  前几个：{pcb_res['sample']}")
    for key in ("layout", "route", "job"):
        if key in log:
            print(f"{key}: {str(log[key])[:160]}")
    if getattr(args, "open", False):
        return _open_project(args.project, layout=False)
    return 0


def cmd_deliver(args) -> int:
    """一条命令产出完整交付：工程 + BOM + 制造交接单 + 封存清单 + 报告。"""
    from .deliver import deliver

    print(f"交付：{args.topology} / {args.project} → {args.out}")
    try:
        res = deliver(args.topology, args.project, args.out, vin=args.vin,
                      do_gen=not args.no_gen, layers=args.layers, thickness=args.thickness,
                      copper_oz=args.copper_oz, qty=args.qty,
                      line_width=args.line_width, line_spacing=args.line_spacing,
                      hole_diameter=args.hole_diameter)
    except ValueError as exc:
        print(f"无法完成：{exc}")
        return 2

    gen = res.get("gen") or {}
    if gen and gen.get("ok") is False:
        print(f"工程生成失败：{gen.get('hint') or gen.get('stage')}（其余资料已产出）")
    elif gen:
        v = gen.get("value") or {}
        stub_n = len([x for x in (v.get("steps") or []) if x.startswith(("stub", "link"))])
        print(f"工程：{stub_n} 条引线，DRC {len(v.get('drc') or [])} 条，已保存 {v.get('saved')}")
    print()
    print("产出：")
    for key in ("report", "bom", "note", "manifest"):
        print(f"  {res[key]}")
    print()
    print(f"工艺待确认：{res['blocked']} 项")
    return 0

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
