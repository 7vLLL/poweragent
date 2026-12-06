"""需求 → 拓扑 → 电路规格 → 设计说明 的编排。

这里只做编排，不做数值计算：拓扑判断来自 `calc.recommend_topology`，
参数来自 `calc.*`，物料来自 `devices` 与 `circuits`。
模型只参与「需求解析」与「文字说明」，它写错数字不会污染数据表——
所有数字都来自确定性代码，模型文字单独成段并标注来源。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .builder import Spec
from .calc import boost_calc, buck_calc, ldo_check, recommend_topology
from .circuits import BUCK_VREF, BOOST_VREF, boost_5v, buck_adj, ldo_3v3
from .llm import Budget, LLMConfig, LLMError, LLMTruncated, chat
from .nlu import Requirement

BUILDERS = {"ldo": ldo_3v3, "buck": buck_adj, "boost": boost_5v}


@dataclass
class Plan:
    requirement: Requirement
    topology: str
    reason: str
    spec: Spec | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.spec is not None and not self.error


def make_plan(req: Requirement, project: str = "PlanOutput") -> Plan:
    """按需求选拓扑并生成电路规格。

    输入是范围时统一用**上限**计算参数：Buck 的电感与占空比在最高输入下最不利，
    LDO 的功耗同样在最高输入下最大。这条假设会写进报告，不藏着。
    """
    topo, why = recommend_topology(req.vin_min, req.vin_max, req.vout, req.iout)
    notes = list(req.assumptions)
    if req.vin_min != req.vin_max:
        notes.append(f"参数按输入上限 {req.vin_max:g}V 计算（最不利工况）")
    plan = Plan(requirement=req, topology=topo, reason=why)
    req.assumptions = notes

    builder = BUILDERS.get(topo)
    if builder is None:
        plan.error = f"{topo} 拓扑当前版本未实现生成，只能给出判断"
        return plan

    try:
        plan.spec = builder(project=project, vin=req.vin_max, vout=req.vout,
                            iout=req.iout)
    except ValueError as exc:
        plan.error = str(exc)
        return plan

    plan.metrics = _metrics_for(topo, req)
    return plan


def _metrics_for(topo: str, req: Requirement) -> dict[str, float]:
    vin = req.vin_max
    if topo == "ldo":
        r = ldo_check(vin, req.vout, req.iout)
        return {"功耗(W)": r.dissipation_w, "效率(%)": r.efficiency * 100,
                "估算结温(℃)": r.tj_est_c or 0.0}
    if topo == "buck":
        r = buck_calc(vin, req.vout, req.iout)
        return {"占空比(实际)": r.duty, "占空比(理想)": r.duty_ideal,
                "电感需求(µH)": r.inductance_h * 1e6,
                "纹波电流(A)": r.delta_il_a, "峰值电流(A)": r.peak_current_a,
                "饱和电流需求(A)": r.required_isat_a,
                "输出电容需求(µF)": r.cout_f * 1e6,
                "分压上臂(Ω)": r.fb_top_ohm, "分压下臂(Ω)": r.fb_bottom_ohm}
    r = boost_calc(vin, req.vout, req.iout, vref=BOOST_VREF)
    return {"占空比(实际)": r.duty, "占空比(理想)": r.duty_ideal,
            "电感需求(µH)": r.inductance_h * 1e6,
            "纹波电流(A)": r.delta_il_a, "峰值电流(A)": r.peak_current_a,
            "饱和电流需求(A)": r.required_isat_a,
            "输出电容需求(µF)": r.cout_f * 1e6,
            "分压上臂(Ω)": r.fb_top_ohm, "分压下臂(Ω)": r.fb_bottom_ohm}


_EXPLAIN_SYSTEM = """你是电源设计审阅者。根据给定事实，用中文写一段 120~200 字的设计说明。

严格要求：
- 只能引用下面提供的数字，不得新增或推算任何数字（包括百分比、倍数）。
- 必须区分「计算需求」与「实际选用」：BOM 上是**实际选用**值，计算需求只是理论值；
  两者不同时要说明差异来自标准档位取整，不要把需求值说成已装到板上的值。
- 不要复述全部字段，重点说明：为什么选这个拓扑、最需要注意的一两个风险。
- 不要输出 Markdown 表格，不要加标题，直接写正文。"""


def explain_design(plan: Plan, config: LLMConfig,
                   budget: Budget | None = None) -> tuple[str, list[str]]:
    """让模型写文字说明，并检查它有没有编造数字。

    返回 (说明文本, 可疑数字列表)。可疑数字非空时由报告显式标注，
    提示读者「这段由模型生成，含未经核对的数值」。
    """
    if plan.spec is None:
        raise ValueError("方案未生成成功，无法写设计说明")
    facts: dict = {
        "需求": plan.requirement.summary(),
        "目标输出电压(V)": plan.requirement.vout,
        "输出电流(A)": plan.requirement.iout,
        "拓扑": plan.topology,
        "拓扑理由": plan.reason,
        "计算参数（理论需求，未直接装上板）": plan.metrics,
    }
    d = plan.spec.facts
    if d:
        facts["实际选用（BOM 上的值）"] = {
            "分压上臂(Ω)": d.fb_top,
            "分压下臂(Ω)": d.fb_bottom,
            "实际输出电压(V)": round(d.actual_vout, 3),
            "选型误差(%)": round(d.fb_error_pct, 2),
            "电感(µH)": round(d.inductance * 1e6, 3) if d.inductance else 0,
            "输出电容(µF)": round(d.cout * 1e6, 3) if d.cout else 0,
        }
    facts["允许引用的数字来源"] = "上列字段即为全部可用数字；需求值与选用值不可混用"
    messages = [
        {"role": "system", "content": _EXPLAIN_SYSTEM},
        {"role": "user", "content": "事实如下（JSON）：\n" + json.dumps(
            facts, ensure_ascii=False, indent=2)},
    ]
    # 推理型模型的 reasoning token 也计入 max_tokens，且各家差异很大（实测 GLM 单是
    # 推理就吃掉 2000）。这里按 3000 → 6000 递增重试，只在实际截断时才多花一次钱。
    result = None
    for limit in (3000, 6000):
        try:
            result = chat(config, messages, temperature=0.2, max_tokens=limit, budget=budget)
        except LLMTruncated:
            result = None            # 预算被推理吃光，换更大预算再试
            continue
        if result.finish_reason != "length":
            break
    if result is None or result.finish_reason == "length":
        raise ValueError(
            "说明文字连续两次被截断（推理把 3000 与 6000 token 预算都用尽了），"
            "该模型在可接受预算内不适合写说明，建议换非推理模型")
    text = result.text.strip()
    return text, suspicious_numbers(text, facts)


def suspicious_numbers(text: str, facts: dict) -> list[str]:
    """找出文字里出现、但事实里没有的数字。

    不是为了拦截（说明文字可以有「3 类风险」这种序数），而是为了**标注**：
    报告会把它们列出来，让读者知道哪些数字不是代码算的。
    """
    allowed = _flatten_numbers(facts)
    out: list[str] = []
    for token in re.findall(r"\d+(?:\.\d+)?", text):
        value = float(token)
        # 用相对容差比较，而不是字符串相等：模型写「7.97」而事实是 7.975，
        # 字符串比对会误报成「自造数字」。
        if any(abs(value - a) <= max(0.02 * abs(a), 0.005) for a in allowed):
            continue
        if token not in out:
            out.append(token)
    return out


def _flatten_numbers(obj) -> list[float]:
    if isinstance(obj, dict):
        out: list[float] = []
        for v in obj.values():
            out.extend(_flatten_numbers(v))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for v in obj:
            out.extend(_flatten_numbers(v))
        return out
    if isinstance(obj, bool):
        return []
    if isinstance(obj, (int, float)):
        return [float(obj)]
    if isinstance(obj, str):
        return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", obj)]
    return []


def _norm_num(value: float) -> str:
    txt = f"{value:.3f}".rstrip("0").rstrip(".")
    return txt or "0"
