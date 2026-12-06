"""电源参数计算与拓扑选择。

全部为确定性纯函数，不调用模型——模型只在规则边界模糊时参与权衡。
这里算错会直接导致选型错误，所以每个公式都配单测，且写明假设。

单位约定：电压 V、电流 A、电感 H、电容 F、频率 Hz、温度 ℃、电阻 Ω。

关于占空比的两种口径（刻意分开，避免公式互相矛盾）：

- `duty`：含效率估算的实际占空比 D = Vout/(Vin·η)。它反映开关管的真实导通比例，
  适合给用户看，也适合判断「是否接近直通」。
- `duty_ideal`：理想占空比 D = Vout/Vin，不含损耗。

电感量必须用**理想伏秒平衡**推导：L = (Vin - Vout)·D_ideal / (fsw·ΔIL)。
若把含效率的 D 代进这个式子，等于把损耗重复计入一次（效率里已经包含了
导通压降与开关损耗），会系统性高估电感约 1/η 倍。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

# 开关电源的默认假设，集中在常量里，便于报告里如实声明
DEFAULT_FSW = 500_000.0          # 开关频率 500 kHz
DEFAULT_ETA = 0.85               # 效率估算（Buck 常见 85%）
DEFAULT_RIPPLE_RATIO = 0.30      # 电感电流纹波占输出电流比例
DEFAULT_VOUT_RIPPLE = 0.01       # 输出电压纹波占输出比例（1%）
DEFAULT_VREF = 0.8               # 反馈基准电压（多数 Buck 为 0.6~0.8V）

# 占空比的物理边界：达到或超过则无法稳压
DUTY_HARD_LIMIT_BUCK = 1.0       # D≥1 意味着输出已高于 Vin·η，无法降压
DUTY_HARD_LIMIT_BOOST = 0.95     # 升压占空比超过 95% 后，开关管与电感应力不可接受
DUTY_WARN = 0.90                 # 超过则提示接近直通


def _require_positive(name: str, value: float) -> None:
    """校验有限正数。拦住 NaN、inf、零与负数——它们会让后续公式算出看似正常的假结果。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是数值，收到 {value!r}")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 必须为有限正数，收到 {value!r}")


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
    duty_ideal: float = 0.0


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
    duty_ideal: float = 0.0


def ldo_check(vin: float, vout: float, iout: float,
              theta_ja: float = 60.0, ta: float = 25.0) -> LdoResult:
    """LDO 可行性与热评估。

    功耗 P = (Vin - Vout) * Iout，其中静态电流远小于输出电流，忽略。
    结温 Tj = Ta + P * Rθja。

    必须先校验正数：负电流会让功耗算成负数，`-1.7W` 看起来远小于 0.5W，
    于是被判为「可行」——与之前 `recommend_topology` 的那处缺陷同类。
    """
    _require_positive("输入电压", vin)
    _require_positive("输出电压", vout)
    _require_positive("输出电流", iout)
    _require_positive("热阻 Rθja", theta_ja)
    if vin <= vout:
        raise ValueError(f"LDO 需要输入电压高于输出电压，收到 {vin}V → {vout}V")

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

    D_act = Vout / (Vin·η)                        含效率的实际占空比
    D_id  = Vout / Vin                            理想占空比
    ΔIL   = ripple_ratio · Iout                   电感纹波电流
    L     = (Vin - Vout)·D_id / (fsw·ΔIL)         电感量（理想伏秒平衡）
    Cout  = ΔIL / (8·fsw·ΔVout)                   输出电容（纹波近似）
    Isat > (Iout + ΔIL/2)·1.3                     饱和电流要求，留 30% 余量
    反馈：Vout = Vref·(1 + Rtop/Rbottom)，取 Rbottom 定值反推 Rtop
    """
    _require_positive("输入电压", vin)
    _require_positive("输出电压", vout)
    _require_positive("输出电流", iout)
    _require_positive("开关频率", fsw)
    _require_positive("反馈基准电压", vref)
    if not 0 < eta <= 1:
        raise ValueError(f"效率必须在 (0, 1] 区间，收到 {eta!r}")
    if not 0 < ripple_ratio < 1:
        raise ValueError(f"纹波系数必须在 (0, 1) 区间，收到 {ripple_ratio!r}")
    if not 0 < vout_ripple_ratio < 0.5:
        raise ValueError(f"输出纹波比例必须在 (0, 0.5) 区间，收到 {vout_ripple_ratio!r}")
    if vin <= vout:
        raise ValueError(f"Buck 需要输入电压高于输出电压，收到 {vin}V → {vout}V")
    if vout <= vref:
        raise ValueError(f"输出电压 {vout}V 必须高于反馈基准 {vref}V，否则分压电阻为负")

    d_ideal = vout / vin
    d_actual = d_ideal / eta
    if d_actual >= DUTY_HARD_LIMIT_BUCK:
        raise ValueError(
            f"考虑 {eta:.0%} 效率后实际占空比 {d_actual:.3f} ≥ 1，"
            f"输入 {vin}V 不足以稳定输出 {vout}V")

    d_il = ripple_ratio * iout
    l = (vin - vout) * d_ideal / (fsw * d_il)
    peak = iout + d_il / 2
    isat = peak * 1.3                      # 留 30% 余量
    dvout = vout * vout_ripple_ratio
    cout = d_il / (8 * fsw * dvout)

    r_bottom = 10_000.0
    r_top = r_bottom * (vout / vref - 1)

    notes: list[str] = []
    if d_actual > DUTY_WARN:
        notes.append(f"含效率的实际占空比约 {d_actual:.2f}，接近直通，建议提高输入或降低输出")
    if peak > 5:
        notes.append(f"峰值电流 {peak:.1f} A，需注意电感与走线载流")
    return BuckResult(
        duty=d_actual, inductance_h=l, delta_il_a=d_il, peak_current_a=peak,
        required_isat_a=isat, cout_f=cout, fb_top_ohm=r_top, fb_bottom_ohm=r_bottom,
        notes=notes, duty_ideal=d_ideal,
    )


def boost_calc(vin: float, vout: float, iout: float,
               fsw: float = DEFAULT_FSW, eta: float = DEFAULT_ETA,
               ripple_ratio: float = DEFAULT_RIPPLE_RATIO,
               vout_ripple_ratio: float = DEFAULT_VOUT_RIPPLE,
               vref: float = 0.6,
               r_bottom: float = 10_000.0) -> BoostResult:
    """Boost（升压）关键参数。

    MT3608 的反馈基准为 0.6V（Buck 常见 0.8V），故 vref 单独给默认值。

    D_act = 1 - Vin·η/Vout                        含效率的实际占空比
    D_id  = 1 - Vin/Vout                          理想占空比
    Iin   = Iout·Vout/(Vin·η)                     输入侧平均电流
    L     = Vin·D_id / (fsw·ΔIL)                  电感量（理想伏秒平衡）
    Cout  = Iout·D_id / (fsw·ΔVout)               输出电容
    """
    _require_positive("输入电压", vin)
    _require_positive("输出电压", vout)
    _require_positive("输出电流", iout)
    _require_positive("开关频率", fsw)
    _require_positive("反馈基准电压", vref)
    _require_positive("下臂电阻", r_bottom)
    if not 0 < eta <= 1:
        raise ValueError(f"效率必须在 (0, 1] 区间，收到 {eta!r}")
    if not 0 < ripple_ratio < 1:
        raise ValueError(f"纹波系数必须在 (0, 1) 区间，收到 {ripple_ratio!r}")
    if not 0 < vout_ripple_ratio < 0.5:
        raise ValueError(f"输出纹波比例必须在 (0, 0.5) 区间，收到 {vout_ripple_ratio!r}")
    if vout <= vin:
        raise ValueError(f"Boost 需要输出电压高于输入电压，收到 {vin}V → {vout}V")
    if vout <= vref:
        raise ValueError(f"输出电压 {vout}V 必须高于反馈基准 {vref}V，否则分压电阻为负")

    d_ideal = 1 - vin / vout
    d_actual = 1 - (vin * eta / vout)
    if d_actual <= 0:
        raise ValueError(f"含效率的占空比 {d_actual:.3f} 非正，该工况无法升压")
    if d_actual >= DUTY_HARD_LIMIT_BOOST:
        raise ValueError(
            f"考虑 {eta:.0%} 效率后实际占空比 {d_actual:.3f} ≥ {DUTY_HARD_LIMIT_BOOST}，"
            f"开关管与电感应力不可接受")

    iin = iout * (vout / vin) / eta
    d_il = ripple_ratio * iin
    l = vin * d_ideal / (fsw * d_il)
    peak = iin + d_il / 2
    isat = peak * 1.3
    dvout = vout * vout_ripple_ratio
    cout = iout * d_ideal / (fsw * dvout)

    r_top = r_bottom * (vout / vref - 1)

    notes: list[str] = []
    if d_actual > 0.85:
        notes.append(f"含效率的实际占空比约 {d_actual:.2f}，峰值电流与应力较大")
    return BoostResult(
        duty=d_actual, inductance_h=l, delta_il_a=d_il, peak_current_a=peak,
        required_isat_a=isat, cout_f=cout, fb_top_ohm=r_top, fb_bottom_ohm=r_bottom,
        notes=notes, duty_ideal=d_ideal,
    )


def recommend_topology(vin_min: float, vin_max: float, vout: float, iout: float,
                       max_ldo_power: float = 0.5) -> tuple[str, str]:
    """规则先行地给出拓扑建议，返回 (拓扑, 理由)。

    规则顺序刻意固定，保证同一输入永远得到同一结论；模型只能在
    `needs_model=True` 的场景下参与，此函数本身不依赖模型。

    参数先做合理性校验：负电流会让功耗算成负数，从而把开关方案误判成
    线性方案（实测 -1A 时输出 -8.70W ≤ 0.5W，判为 LDO 可行）。
    """
    _require_positive("输出电流", iout)
    _require_positive("输出电压", vout)
    _require_positive("最低输入电压", vin_min)
    _require_positive("最高输入电压", vin_max)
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
