"""本地器件表。

为什么不靠在线检索选型：实测 `lib_Device.search` 是模糊匹配，搜「4.7uH 电感」返回
68µH 和共模电感，搜「0603 10k」返回一堆不相干结果；而且大部分器件的 description
（电气参数）为空，只有少数带立创料号的器件才有。

因此这里维护一份**经过实测确认**的器件表：库里确实存在、名字精确可检索、
参数已知（或明确标注未知）。选型查这张表，生成时用表里的精确器件名。

每条记录的 params 都是从 `lib_Device.getByLcscIds` 原样取回的 description，
没有改写；标为 None 表示该器件取不到参数（生成仍可用，只是无法做电气裕量校验）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .devparam import get_param, parse_description, parse_quantity, parse_range


@dataclass(frozen=True)
class DeviceEntry:
    key: str                       # 内部标识
    device: str                    # 库内精确器件名（用于 search 精确定位）
    role: str                      # buck_ic / ldo / cap / ind / res
    lcsc: Optional[str] = None     # 立创料号
    params: Optional[str] = None   # 实测 description 原文
    pins: Optional[dict] = None    # 实测引脚名 → 引脚号
    value: Optional[float] = None  # 标称值：电阻 Ω、电容 F、电感 H


# 全部数据来自 2026-12-06 的实测返回
DEVICES: dict[str, DeviceEntry] = {
    # 降压控制器：参数完整（功能类型/输入电压/输出电流）
    "buck_3a": DeviceEntry(
        key="buck_3a",
        device="TPS54302DDCR_C316459",
        role="buck_ic",
        lcsc="C316459",
        params="功能类型:降压型;输入电压:4.5V~28V;输出电流(最大值):3A;",
        pins={"GND": 1, "SW": 2, "VIN": 3, "FB": 4, "EN": 5, "BOOT": 6},
    ),
    # 线性稳压：参数完整（含 PSRR）
    "ldo_3v3_1a": DeviceEntry(
        key="ldo_3v3_1a",
        device="AMS1117-3.3_C6186",
        role="ldo",
        lcsc="C6186",
        params="输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1A;"
               "电源纹波抑制比(PSRR):72dB@(120Hz);输出类型:固定;",
        pins={"GND": 1, "VOUT": 2, "VIN": 3},   # 实测 4 脚 pinName 也是 VOUT，非 TAB
    ),
    # 升压控制器：参数完整
    "boost_mt3608": DeviceEntry(
        key="boost_mt3608",
        device="MT3608_C49339555",
        role="boost_ic",
        lcsc="C49339555",
        params="功能类型:升压型;工作电压:2.5V~24V;输出电压:28V;输出电流:-;输出类型:可调;",
        pins={"SW": 1, "GND": 2, "FB": 3, "EN": 4, "VIN": 5, "NC": 6},
    ),
    # 肖特基二极管：库内存在，取不到参数（无法校验反向耐压与正向压降）
    "diode_ss34": DeviceEntry(
        key="diode_ss34",
        device="SS34",
        role="diode",
        lcsc=None,
        params=None,
        pins={"K": 1, "A": 2},   # 实测 1=K(阴极) 2=A(阳极)
        value=None,
    ),
    # 电容：参数完整
    "cap_100n_0603": DeviceEntry(
        key="cap_100n_0603",
        device="CC0603KRX7R9BB104",
        role="cap",
        lcsc=None,
        params="容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;",
        pins={"1": 1, "2": 2},   # 实测 pinName 就是 "1"/"2"
        value=100e-9,            # 100nF
    ),
    # 10µF 电容：库内存在，取不到参数（无法校验 ESR）
    "cap_10u": DeviceEntry(
        key="cap_10u",
        device="CL21A106KPFNNNE",
        role="cap",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=10e-6,             # 10µF
    ),
    # 4.7µF 电容：库内存在，取不到参数
    "cap_4u7": DeviceEntry(
        key="cap_4u7",
        device="CL21A475KPFNNNE",
        role="cap",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=4.7e-6,            # 4.7µF
    ),
    # 10µH 电感：库内存在，取不到参数（无法校验饱和电流）
    "ind_10u": DeviceEntry(
        key="ind_10u",
        device="SWPA6045S100MT",
        role="ind",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=10e-6,             # 10µH
    ),
    # 电感：库内存在，但取不到电气参数（无法校验饱和电流，如实标注）
    "ind_4u7": DeviceEntry(
        key="ind_4u7",
        device="SWPA6045S4R7MT",
        role="ind",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=4.7e-6,            # 4.7µH   # 实测 pinName 就是 "1"/"2"
    ),
    # 31.6k 电阻：库内存在（实测搜索命中 RC0603FR-0731K6L）
    "res_31k6": DeviceEntry(
        key="res_31k6",
        device="RC0603FR-0731K6L",
        role="res",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=31_600.0,
    ),
    # 75k 电阻：库内存在（实测搜索命中 CRCW060375K0FKEA）
    "res_75k": DeviceEntry(
        key="res_75k",
        device="CRCW060375K0FKEA",
        role="res",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=75_000.0,
    ),
    # === 以下 11 个料号于 2026-12-06 逐个精确检索确认存在（引脚数 2），
    #     名称与库内完全一致；参数仍取不到（description 为空），只知标称值 ===
    "res_13k": DeviceEntry(key="res_13k", device="RC0603FR-0713KL", role="res",
                           pins={"1": 1, "2": 2}, value=13_000.0),
    "res_20k": DeviceEntry(key="res_20k", device="RC0603FR-0720KL", role="res",
                           pins={"1": 1, "2": 2}, value=20_000.0),
    "res_24k": DeviceEntry(key="res_24k", device="RC0603FR-0724KL", role="res",
                           pins={"1": 1, "2": 2}, value=24_000.0),
    "res_33k": DeviceEntry(key="res_33k", device="RC0603FR-0733KL", role="res",
                           pins={"1": 1, "2": 2}, value=33_000.0),
    "res_47k": DeviceEntry(key="res_47k", device="RC0603FR-0747KL", role="res",
                           pins={"1": 1, "2": 2}, value=47_000.0),
    "res_52k3": DeviceEntry(key="res_52k3", device="RC0603FR-0752K3L", role="res",
                            pins={"1": 1, "2": 2}, value=52_300.0),
    "res_100k": DeviceEntry(key="res_100k", device="RC0603FR-07100KL", role="res",
                            pins={"1": 1, "2": 2}, value=100_000.0),
    "res_150k": DeviceEntry(key="res_150k", device="RC0603FR-07150KL", role="res",
                            pins={"1": 1, "2": 2}, value=150_000.0),
    "ind_6u8": DeviceEntry(key="ind_6u8", device="SWPA6045S6R8MT", role="ind",
                           pins={"1": 1, "2": 2}, value=6.8e-6),
    "ind_15u": DeviceEntry(key="ind_15u", device="SWPA6045S150MT", role="ind",
                           pins={"1": 1, "2": 2}, value=15e-6),
    "ind_22u": DeviceEntry(key="ind_22u", device="SWPA6045S220MT", role="ind",
                           pins={"1": 1, "2": 2}, value=22e-6),

    # 电阻：库内存在，取不到参数
    "res_10k_0603": DeviceEntry(
        key="res_10k_0603",
        device="RC0603FR-0710KL",
        role="res",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
        value=10_000.0,          # 10kΩ   # 实测 pinName 就是 "1"/"2"
    ),
}


def get(key: str) -> DeviceEntry:
    if key not in DEVICES:
        raise KeyError(f"器件表中没有 {key}；可选：{', '.join(sorted(DEVICES))}")
    return DEVICES[key]


def by_role(role: str) -> list[DeviceEntry]:
    return [d for d in DEVICES.values() if d.role == role]


def check_pins_against_live(entry: DeviceEntry,
                            live_pins: dict[str, str | set[str] | list[str]]) -> list[str]:
    """把表里的引脚号与运行时读到的 pinName 对照，返回差异说明。

    live_pins 形如 {"GND": "1", "VOUT": {"2", "4"}}。同一功能名可能对应多个引脚
    （实测 AMS1117 的 2 脚与 4 脚都叫 VOUT），所以按**集合**比对：
    表里记的编号只要出现在该名字的集合里就算一致。

    用途：器件库若被更新导致引脚定义变化，这里能立刻发现，而不是画出一块错板。
    """
    if not entry.pins:
        return []
    problems: list[str] = []
    for name, num in entry.pins.items():
        raw = live_pins.get(name)
        if raw is None:
            problems.append(f"{entry.device}: 运行时找不到名为 {name} 的引脚（表里记为 {num}）")
            continue
        nums = {str(x) for x in (raw if isinstance(raw, (set, list)) else {raw})}
        if str(num) not in nums:
            problems.append(f"{entry.device}: 引脚 {name} 表中为 {num}，运行时为 {sorted(nums)}")
    return problems


def nearest(role: str, target: float, at_least: bool = False) -> DeviceEntry:
    """在指定角色里找标称值最接近 target 的器件。

    用对数距离而非线性差：阻值/容值跨越多个数量级，线性距离会系统性偏向大值。
    例：目标 33k，候选 10k 与 100k，线性距离分别是 23k 与 67k（选 10k），
    对数距离才是合理的“相对偏差”。

    at_least=True 时只取不小于目标的档位；**没有更大档位就报错，不降级**。
    早期版本在这里返回最大档位，于是目标 1000µF 会被静默选成 10µF——
    容值差两个数量级却不报错，与「宁可拒绝也不给错电路」的原则冲突。
    """
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError(f"目标值必须是数值，收到 {target!r}")
    if not math.isfinite(target) or target <= 0:
        raise ValueError(f"目标值必须为有限正数，收到 {target!r}")
    cands = [d for d in DEVICES.values() if d.role == role and d.value]
    if not cands:
        raise KeyError(f"器件表里没有带标称值的 {role} 器件")

    if at_least:
        # 电感和电容取“不小于”目标值：感值/容值偏小会让纹波超标，
        # 偏大只是体积与成本代价，工程上后者可接受。
        bigger = [d for d in cands if d.value >= target]
        if not bigger:
            avail = sorted(d.value for d in cands)
            raise ValueError(
                f"器件表中 {role} 没有不小于 {target:.6g} 的档位，现有 {avail}")
        return min(bigger, key=lambda d: d.value)
    return min(cands, key=lambda d: abs(math.log(d.value / target)))


def pick_divider(vout: float, vref: float, r_bottom: float = 10_000.0,
                 max_series: int = 3, max_error: float = 0.05):
    """挑反馈分压的上臂电阻，返回 (器件, 颗数, 实际阻值, 实际 Vout, 相对误差)。

    只允许**同值电阻串联**（最多 max_series 颗），避免组合爆炸；
    误差超过 max_error 直接抛错——宁可拒绝生成，也不给一个输出电压偏一截的电路。

    选优时给颗粒数加了一点代价（每多一颗按 1 个百分点误差折算）：
    否则「3 颗 24k 误差 1.8%」会击败「1 颗 75k 误差 2.3%」——多两颗料、多两个焊点，
    只为 0.5 个百分点，工程上不划算。

    注意「串联」是调用方的责任：本函数返回颗数，电路模板必须把它们首尾串起来
    （VOUT→R1→中点→R2→FB）。早期模板把多颗电阻都接在 VOUT 与 FB 之间，
    等于并联，实际阻值只有 1/n，3.3V 目标会输出 1.6V 类错误由此而来。

    例：目标 3.3V、Vref 0.8V、下臂 10k → 上臂需 31.25k → 选 31.6k，误差 1.1%。
    """
    for name, val in (("目标输出电压", vout), ("反馈基准", vref), ("下臂电阻", r_bottom)):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
            raise ValueError(f"{name} 必须为有限正数，收到 {val!r}")
    if vout <= vref:
        raise ValueError(f"目标电压 {vout}V 必须高于基准 {vref}V，否则上臂电阻为负")
    if max_series < 1:
        raise ValueError(f"最多串联颗数必须 ≥ 1，收到 {max_series}")
    if not 0 < max_error < 0.5:
        raise ValueError(f"误差上限应在 (0, 0.5) 区间，收到 {max_error!r}")

    target = r_bottom * (vout / vref - 1)

    best = None
    for n in range(1, max_series + 1):
        entry = nearest("res", target / n)
        actual = entry.value * n
        actual_vout = vref * (1 + actual / r_bottom)
        err = abs(actual / target - 1)
        cost = err + 0.01 * (n - 1)     # 每多一颗折算 1 个百分点
        if best is None or cost < best[5]:
            best = (entry, n, actual, actual_vout, err, cost)

    if best is None or best[4] > max_error:
        cands = sorted({d.value for d in DEVICES.values() if d.role == "res"})
        raise ValueError(
            f"器件表无法满足 {vout}V 反馈分压：需上臂 {target:.0f}Ω，"
            f"现有阻值 {cands} 组合后最小误差仍为 {best[4]*100:.1f}%"
            if best else f"器件表无法满足 {vout}V 反馈分压")
    return best[:5]


def check_ratings(entry: DeviceEntry, vin: float, iout: float) -> list[str]:
    """用器件表里的实测参数校验主控芯片的额定值。

    这些参数（如 `输入电压:4.5V~28V;输出电流(最大值):3A`）一直躺在器件表里，
    但此前从未参与校验——结果是 30V 输入或 4A 输出也能「生成成功、DRC 0 违例」，
    而实物是超规格工作。**超规格比缺少功能更危险**，因为报告看不出问题。

    返回问题列表，空表示在额定范围内。参数缺失时不做判断（不臆造额定值）。
    """
    problems: list[str] = []
    params = parse_description(entry.params or "")
    if not params:
        return problems

    vin_text = get_param(params, "输入电压")
    rng = parse_range(vin_text) if vin_text else None
    if rng is not None:
        lo, hi = rng
        if not lo <= vin <= hi:
            problems.append(f"{entry.device} 输入电压额定 {vin_text}，实际输入 {vin:g}V 超范围")
    else:
        # 「工作电压」有两种写法：区间（MT3608: 2.5V~24V）与单值上限（AMS1117: 15V）。
        # 单值不能当成精确值来比对，否则 3.6V 输入会被判为「不等于 15V」而报错。
        work_text = get_param(params, "工作电压")
        if work_text:
            if "~" in work_text or "～" in work_text:
                wrng = parse_range(work_text)
                if wrng and not wrng[0] <= vin <= wrng[1]:
                    problems.append(
                        f"{entry.device} 工作电压额定 {work_text}，实际输入 {vin:g}V 超范围")
            else:
                q = parse_quantity(work_text)
                if q and vin > q[0]:
                    problems.append(f"{entry.device} 工作电压上限 {work_text}，实际输入 {vin:g}V 超标")

    imax_text = get_param(params, "输出电流(最大值)", "输出电流")
    qi = parse_quantity(imax_text) if imax_text else None
    if qi and iout > qi[0]:
        problems.append(f"{entry.device} 输出电流额定 {imax_text}，实际 {iout:g}A 超标")

    return problems
