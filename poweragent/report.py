"""把方案渲染成可读报告（Markdown）。

报告里的每个数字都来自确定性代码（calc / devices / Spec.facts），
模型只可能出现在最后一节「设计说明」，且该节会列出「疑似模型自造的数字」，
让读者一眼分清哪些数字可复算、哪些只是文字。

这样做的原因：模型很擅长把数字写得很像真的。若把它的文字与计算结果混排，
读者无法分辨。分开呈现是唯一诚实的做法。
"""

from __future__ import annotations

from .devices import DEVICES
from .plan import Plan

_ROLE_CN = {
    "buck_ic": "主控", "boost_ic": "主控", "ldo": "主控",
    "cap": "电容", "ind": "电感", "res": "电阻", "diode": "二极管",
}

def _fmt(val: float) -> str:
    """人类可读的数字格式。

    不能用 `:.4g`：31250 会被渲染成 `3.125e+04`，报告里出现科学计数法不可读。
    """
    if val == int(val):
        return f"{int(val)}"
    if abs(val) >= 1000:
        return f"{val:.0f}"
    if abs(val) >= 1:
        return f"{val:.3f}".rstrip("0").rstrip(".")
    return f"{val:.5f}".rstrip("0").rstrip(".")


_LIMITS = """\
- 器件表只覆盖实测确认存在的料号，表外需求会拒绝生成并列出可用档位。
- 电感饱和电流、电容 ESR 与耐压、二极管反向耐压取不到参数，**未校验应力裕量**。
- 原理图 DRC 只保证连接正确，不保证选型满足全部降额要求。
- 未做热仿真与环路稳定性分析；LDO 的结温为 θja 估算值。"""


def _role_of(device: str) -> str:
    for entry in DEVICES.values():
        if entry.device == device:
            return _ROLE_CN.get(entry.role, entry.role)
    return "其他"


def render(plan: Plan, raw_text: str = "", explanation: str = "",
           stray_numbers: list[str] | None = None) -> str:
    req = plan.requirement
    has_model = bool(explanation.strip())
    L: list[str] = []
    counter = {"n": 0}

    def sec(title: str) -> None:
        """按实际出现顺序编号，避免「没有第 7 节却出现第 8 节」。"""
        counter["n"] += 1
        L.append(f"## {counter['n']}. {title}")
        L.append("")
    L.append(f"# 电源方案：{req.summary()}")
    L.append("")
    L.append(f"拓扑：**{plan.topology}**"
             f"（需求来源：{'模型解析' if req.source == 'llm' else '规则解析'}）")
    L.append("")

    sec("需求解析")
    if raw_text:
        L.append(f"- 原始需求：`{raw_text.strip()}`")
    L.append(f"- 解析结果：{req.summary()}")
    L.append(f"- 解析方式：{'模型（经本地校验）' if req.source == 'llm' else '规则'}")

    if req.source == "llm":
        L.append(f"- 模型置信度：{req.confidence:.2f}")
    if req.assumptions:
        L.append("- 假设：")
        for a in req.assumptions:
            L.append(f"  - {a}")
    L.append("")

    sec("拓扑判断")
    L.append(f"{plan.topology}：{plan.reason}")
    L.append("")

    if plan.metrics:
        sec("关键参数（代码计算，可复算）")
        L.append("| 参数 | 数值 |")
        L.append("|---|---|")
        for key, val in plan.metrics.items():
            L.append(f"| {key} | {_fmt(val)} |")
        L.append("")

    spec = plan.spec
    if spec is None:
        sec("生成结果")
        L.append(f"未生成电路：{plan.error or '未知原因'}")
        L.append("")
        sec("限制声明")
        L.append(_LIMITS)
        return "\n".join(L) + "\n"

    facts = spec.facts
    if facts and facts.fb_top:
        sec("反馈分压核对")
        L.append(f"- 目标 {facts.target_vout:g}V")
        L.append(f"- 上臂 {facts.fb_top:.0f}Ω / 下臂 {facts.fb_bottom:.0f}Ω")
        L.append(f"- 实际 {facts.actual_vout:.2f}V（误差 {facts.fb_error_pct:.1f}%）")
        L.append("")

    sec("物料清单")
    L.append("| 位号 | 器件 | 类别 |")
    L.append("|---|---|---|")
    for part in spec.parts:
        L.append(f"| {part.des} | {part.device} | {_role_of(part.device)} |")
    L.append("")
    L.append(f"共 {len(spec.parts)} 个器件、{len(spec.nets)} 个网络。")
    L.append("")

    problems = spec.validate()
    sec("生成前自检")
    if problems:
        L.append("未通过：")
        for p in problems:
            L.append(f"- {p}")
    else:
        L.append("规格校验通过（项目名、位号唯一性、网络名、引脚归属、器件间距、轴距）。")
    L.append("")

    if has_model:
        sec("设计说明（模型生成）")
        L.append(explanation.strip())
        L.append("")
        if stray_numbers:
            L.append("> 注意：以上文字含下列数字，它们**不在计算结果中**，"
                     "可能是模型自行推断：")
            L.append("> " + "、".join(stray_numbers))
            L.append("")

    sec("限制声明")
    L.append(_LIMITS)
    return "\n".join(L) + "\n"
