"""按拓扑生成电路规格（Spec）。

关键点：**器件由参数计算的结果决定**，不是写死的。
早期版本这里硬编码了 10k 电阻做反馈分压，导致 3.3V 目标实际只输出 1.6V——
连接完全正确，但输出电压差一半，而 DRC 查不出来。

现在每个值都来自 calc 的计算结果，再经 devices 的选型函数落到具体物料：
- 分压电阻按 Vref 反推，误差超限直接拒绝生成（宁可不生成，不给错电路）；
- 电容按计算需求并联足量颗数；
- 电感按计算感值取最近档位。

连接表仍按**引脚功能名**书写（U1.VIN / U1.SW / U1.FB），换同功能芯片不必改。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .builder import Net, Part, Spec
from .calc import boost_calc, buck_calc, ldo_check
from .devices import get, nearest, pick_divider

# 经验取值（非计算结果，属设计约定，集中在此便于审阅）
BUCK_VREF = 0.8       # TPS54302 反馈基准
BOOST_VREF = 0.6      # MT3608 反馈基准
BULK_IN_CAP = 10e-6   # 输入电容
LDO_OUT_CAP = 10e-6   # AMS1117 典型应用建议 10µF 以上
BOOT_CAP = 100e-9     # 自举电容（芯片要求）


@dataclass
class DesignFacts:
    """生成时算出来的关键值，用于报告与自检核对。"""
    topology: str
    target_vout: float
    actual_vout: float
    fb_top: float
    fb_bottom: float
    fb_error_pct: float
    inductance: float
    cout: float
    note: list[str]


def _cap_bank(prefix: str, start_at: int, target: float, x0: float, y: float,
              step: float = 90.0) -> tuple[list[Part], int]:
    """用同值电容并联凑到 target，返回 (器件列表, 下一可用序号)。"""
    one = nearest("cap", target, at_least=True)
    count = max(1, math.ceil(target / one.value))
    parts = [Part(f"{prefix}{start_at + i}", one.device, x0 + i * step, y)
             for i in range(count)]
    return parts, start_at + count


def ldo_3v3(project: str = "LdoGen", vin: float = 5.0, vout: float = 3.3,
            iout: float = 0.5) -> Spec:
    """AMS1117-3.3 最小系统。芯片是固定 3.3V 输出版，其它电压显式拒绝。"""
    if abs(vout - 3.3) > 0.05:
        raise ValueError(f"器件表中的 LDO 为 3.3V 固定输出，无法满足 {vout}V")
    check = ldo_check(vin, 3.3, iout)
    if not check.feasible:
        raise ValueError("LDO 工况不可行：" + "；".join(check.notes or ["结温超限"]))

    u = get("ldo_3v3_1a")
    cin = nearest("cap", BULK_IN_CAP)
    cout = nearest("cap", LDO_OUT_CAP)
    spec = Spec(
        project=project,
        parts=[
            Part("U1", u.device, 300, 300),
            Part("C1", cin.device, 150, 400),
            Part("C2", cout.device, 450, 400),
        ],
        nets=[
            Net("VIN", ["C1.1", "U1.VIN"]),
            Net("GND", ["C1.2", "U1.GND", "C2.2"]),
            Net("VOUT", ["C2.1", "U1.VOUT"]),   # VOUT 同时是 2 脚与 4 脚，会一并连上
        ],
    )
    spec.facts = DesignFacts("ldo", vout, 3.3, 0.0, 0.0, 0.0,
                             0.0, cout.value or LDO_OUT_CAP, check.notes)
    return spec


def buck_adj(project: str = "BuckGen", vin: float = 12.0, vout: float = 3.3,
             iout: float = 2.0) -> Spec:
    """TPS54302 降压：输入电容、输出电容、电感、自举电容、反馈分压。

    连接依据（TPS54302 典型应用）：
      VIN 接输入电容与使能；SW 接电感与自举电容；BOOT 接自举电容另一端；
      FB 接分压中点；VOUT 为电感另一端与输出电容。
    """
    r = buck_calc(vin, vout, iout)
    u = get("buck_3a")
    cin = nearest("cap", BULK_IN_CAP)
    cout = nearest("cap", r.cout_f, at_least=True)
    ind = nearest("ind", r.inductance_h, at_least=True)
    cboot = nearest("cap", BOOT_CAP)
    r_top, n_top, top_val, real_vout, err = pick_divider(vout, BUCK_VREF, r.fb_bottom_ohm)
    r_bot = nearest("res", r.fb_bottom_ohm)

    parts = [
        Part("U1", u.device, 500, 400),
        Part("C1", cin.device, 300, 500),
        Part("C2", cout.device, 700, 500),
        Part("L1", ind.device, 300, 300),
        Part("C3", cboot.device, 300, 200),
    ]
    for i in range(n_top):
        parts.append(Part(f"R{i + 1}", r_top.device, 600 + i * 90, 300))
    bot_index = n_top + 1
    parts.append(Part(f"R{bot_index}", r_bot.device, 600, 200))

    top_heads = [f"R{i + 1}.1" for i in range(n_top)]
    top_tails = [f"R{i + 1}.2" for i in range(n_top)]

    spec = Spec(
        project=project,
        parts=parts,
        nets=[
            Net("VIN", ["U1.VIN", "C1.1", "U1.EN"]),
            Net("SW", ["U1.SW", "L1.1", "C3.2"]),
            Net("BOOT", ["U1.BOOT", "C3.1"]),
            Net("VOUT", ["L1.2", "C2.1"] + top_heads),
            Net("FB", ["U1.FB"] + top_tails + [f"R{bot_index}.1"]),
            Net("GND", ["U1.GND", "C1.2", "C2.2", f"R{bot_index}.2"]),
        ],
    )
    spec.facts = DesignFacts("buck", vout, real_vout, top_val, r_bot.value or 0.0,
                             err * 100, r.inductance_h, cout.value or r.cout_f, r.notes)
    return spec


def boost_5v(project: str = "BoostGen", vin: float = 3.7, vout: float = 5.0,
             iout: float = 1.0) -> Spec:
    """MT3608 升压：输入电容、电感、肖特基、输出电容组、反馈分压。

    连接依据（MT3608 实测引脚 SW/GND/FB/EN/VIN/NC，无 BOOT 脚）：
      VIN 接输入电容与电感，EN 拉高常开；SW 接电感另一端与二极管阳极；
      二极管阴极出 VOUT；FB 接分压中点。NC 脚按规格悬空。
    """
    r = boost_calc(vin, vout, iout, vref=BOOST_VREF)
    u = get("boost_mt3608")
    d = get("diode_ss34")
    cin = nearest("cap", BULK_IN_CAP)
    cout_parts, next_idx = _cap_bank("C", 2, r.cout_f, 700, 500)
    ind = nearest("ind", r.inductance_h, at_least=True)
    r_top, n_top, top_val, real_vout, err = pick_divider(vout, BOOST_VREF, r.fb_bottom_ohm)
    r_bot = nearest("res", r.fb_bottom_ohm)

    parts = [
        Part("U1", u.device, 500, 400),
        Part("C1", cin.device, 300, 500),
        *cout_parts,
        Part("L1", ind.device, 300, 300),
        Part("D1", d.device, 600, 400),
    ]
    for i in range(n_top):
        parts.append(Part(f"R{i + 1}", r_top.device, 600 + i * 90, 250))
    bot_index = n_top + 1
    parts.append(Part(f"R{bot_index}", r_bot.device, 600, 150))

    cout_top = [f"C{i}.1" for i in range(2, next_idx)]
    cout_bot = [f"C{i}.2" for i in range(2, next_idx)]

    spec = Spec(
        project=project,
        parts=parts,
        nets=[
            Net("VIN", ["U1.VIN", "U1.EN", "C1.1", "L1.1"]),
            Net("SW", ["U1.SW", "L1.2", "D1.A"]),
            Net("VOUT", ["D1.K"] + cout_top + [f"R{i + 1}.1" for i in range(n_top)]),
            Net("FB", ["U1.FB"] + [f"R{i + 1}.2" for i in range(n_top)] + [f"R{bot_index}.1"]),
            Net("GND", ["U1.GND", "C1.2"] + cout_bot + [f"R{bot_index}.2"]),
        ],
        allow_float=["U1.NC"],
    )
    spec.facts = DesignFacts("boost", vout, real_vout, top_val, r_bot.value or 0.0,
                             err * 100, r.inductance_h, r.cout_f, r.notes)
    return spec
