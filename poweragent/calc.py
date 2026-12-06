"""电源参数计算与拓扑选择。

全部为确定性纯函数，不调用模型——模型只在规则边界模糊时参与权衡。
这里算错会直接导致选型错误，所以每个公式都配单测，且写明假设。

单位约定：电压 V、电流 A、电感 H、电容 F、频率 Hz、温度 ℃、电阻 Ω。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# 开关电源的默认假设，集中在常量里，便于报告里如实声明
DEFAULT_FSW = 500_000.0          # 开关频率 500 kHz
DEFAULT_ETA = 0.85               # 效率估算（Buck 常见 85%）
DEFAULT_RIPPLE_RATIO = 0.30      # 电感电流纹波占输出电流比例
DEFAULT_VOUT_RIPPLE = 0.01       # 输出电压纹波占输出比例（1%）
DEFAULT_VREF = 0.8               # 反馈基准电压（多数 Buck 为 0.6~0.8V）


@dataclass
class LdoResult:
    dissipation_w: float
    efficiency: float
    tj_est_c: Optional[float]
    feasible: bool
    notes: list[str] = field(default_factory=list)


@dataclass
class BuckResult:
    duty: float
    inductance_h: float
    delta_il_a: float
    peak_current_a: float
    required_isat_a: float
    cout_f: float
    fb_top_ohm: float
    fb_bottom_ohm: float
    notes: list[str] = field(default_factory=list)


@dataclass
class BoostResult:
    duty: float
    inductance_h: float
    delta_il_a: float
    peak_current_a: float
    required_isat_a: float
    cout_f: float
    fb_top_ohm: float = 0.0
    fb_bottom_ohm: float = 0.0
    notes: list[str] = field(default_factory=list)


def ldo_check(vin: float, vout: float, iout: float,
              theta_ja: float = 60.0, ta: float = 25.0) -> LdoResult:
    """LDO 可行性与热评估。

    功耗 P = (Vin - Vout) * Iout，其中静态电流远小于输出电流，忽略。
    结温 Tj = Ta + P * Rθja。
    """
    if vin <= vout:
        raise ValueError("LDO 需要输入电压高于输出电压")
    drop = vin - vout
    p = drop * iout
    eta = vout / vin
    tj = ta + p * theta_ja
    notes: list[str] = []
    feasible = True
    if p > 0.5:
        notes.append(f"功耗 {p:.2f} W，需要散热设计")
    if tj > 125:
        feasible = False
        notes.append(f"估算结温 {tj:.0f} ℃ 超过 125 ℃，不可行")
    return LdoResult(p, eta, tj, feasible, notes)


def buck_calc(vin: float, vout: float, iout: float,
              fsw: float = DEFAULT_FSW, eta: float = DEFAULT_ETA,
              ripple_ratio: float = DEFAULT_RIPPLE_RATIO,
              vout_ripple_ratio: float = DEFAULT_VOUT_RIPPLE,
              vref: float = DEFAULT_VREF) -> BuckResult:
    """Buck（降压）关键参数。

    D   = Vout / (Vin * eta)                      占空比（含效率）
    ΔIL = ripple_ratio * Iout                    电感纹波电流
    L   = (Vin - Vout) * D / (fsw * ΔIL)         电感量（伏秒平衡）
    Cout= ΔIL / (8 * fsw * ΔVout)                输出电容（纹波近似）
    Isat> Iout + ΔIL / 2                         电感饱和电流要求
    反馈：Vout = Vref * (1 + Rtop/Rbottom)，取 Rbottom 定值反推 Rtop
    """
    if vin <= vout:
        raise ValueError("Buck 需要输入电压高于输出电压")
    if iout <= 0 or fsw <= 0:
        raise ValueError("输出电流与开关频率必须为正")

    d = vout / (vin * eta)
    if d >= 1:
        raise ValueError(f"占空比 {d:.3f} ≥ 1，该工况无法用 Buck 实现")

    d_il = ripple_ratio * iout
    l = (vin - vout) * d / (fsw * d_il)
    peak = iout + d_il / 2
    isat = peak * 1.3                      # 留 30% 余量
    dvout = vout * vout_ripple_ratio
    cout = d_il / (8 * fsw * dvout)

    r_bottom = 10_000.0
    r_top = r_bottom * (vout / vref - 1)

    notes: list[str] = []
    if d > 0.9:
        notes.append(f"占空比 {d:.2f} 偏高，接近直通，建议提高输入或降低输出")
    if peak > 5:
        notes.append(f"峰值电流 {peak:.1f} A，需注意电感与走线载流")
    return BuckResult(d, l, d_il, peak, isat, cout, r_top, r_bottom, notes)


def boost_calc(vin: float, vout: float, iout: float,
               fsw: float = DEFAULT_FSW, eta: float = DEFAULT_ETA,
               ripple_ratio: float = DEFAULT_RIPPLE_RATIO,
               vout_ripple_ratio: float = DEFAULT_VOUT_RIPPLE,
               vref: float = 0.6,
               r_bottom: float = 10_000.0) -> BoostResult:
    """Boost（升压）关键参数。

    MT3608 的反馈基准为 0.6V（Buck 常见 0.8V），故 vref 单独给默认值。
    反馈分压 Vout = Vref * (1 + Rtop/Rbottom)，固定 Rbottom 反推 Rtop。

    D   = 1 - Vin * eta / Vout
    ΔIL 按输入侧电流计算（Iin = Iout / (1 - D) * eta 近似）
    L   = Vin * D / (fsw * ΔIL)
    """
    if vout <= vin:
        raise ValueError("Boost 需要输出电压高于输入电压")
    if iout <= 0 or fsw <= 0:
        raise ValueError("输出电流与开关频率必须为正")

    d = 1 - (vin * eta / vout)
    if d <= 0 or d >= 0.95:
        raise ValueError(f"占空比 {d:.3f} 超出 Boost 合理范围")

    iin = iout * (vout / vin) / eta
    d_il = ripple_ratio * iin
    l = vin * d / (fsw * d_il)
    peak = iin + d_il / 2
    isat = peak * 1.3
    dvout = vout * vout_ripple_ratio
    cout = iout * d / (fsw * dvout)

    r_top = r_bottom * (vout / vref - 1)

    notes: list[str] = []
    if d > 0.8:
        notes.append(f"占空比 {d:.2f} 偏高，峰值电流与应力较大")
    return BoostResult(d, l, d_il, peak, isat, cout, r_top, r_bottom, notes)


def recommend_topology(vin_min: float, vin_max: float, vout: float, iout: float,
                       max_ldo_power: float = 0.5) -> tuple[str, str]:
    """规则先行地给出拓扑建议，返回 (拓扑, 理由)。

    规则顺序刻意固定，保证同一输入永远得到同一结论；模型只能在
    `needs_model=True` 的场景下参与，此函数本身不依赖模型。

    参数先做合理性校验：负电流会让功耗算成负数，从而把开关方案误判成
    线性方案（实测 -1A 时输出 -8.70W ≤ 0.5W，判为 LDO 可行）。
    """
    if iout <= 0:
        raise ValueError(f"输出电流必须为正，收到 {iout}")
    if vout <= 0:
        raise ValueError(f"输出电压必须为正，收到 {vout}")
    if vin_min <= 0 or vin_max <= 0:
        raise ValueError(f"输入电压必须为正，收到 {vin_min}~{vin_max}")
    if vin_min > vin_max:
        raise ValueError(f"输入范围颠倒：{vin_min} > {vin_max}")
    if vin_max < vout:
        return "boost", f"最高输入 {vin_max}V 低于输出 {vout}V，必须升压"
    if vin_min > vout:
        drop_min = vin_min - vout
        p_worst = drop_min * iout
        if p_worst <= max_ldo_power:
            return "ldo", (f"最低压差 {drop_min:.2f}V × {iout}A = {p_worst:.2f}W "
                           f"不超过 {max_ldo_power}W，线性方案更简单且无开关噪声")
        return "buck", (f"最低压差下线性方案功耗 {p_worst:.2f}W 超过 {max_ldo_power}W，"
                        "需散热或改用开关方案")
    if vin_min <= vout <= vin_max:
        return "buck-boost", "输入范围跨越输出电压，需升降压"
    return "buck", "输入高于输出，默认降压"
