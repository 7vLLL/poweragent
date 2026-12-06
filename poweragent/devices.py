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

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class DeviceEntry:
    key: str                       # 内部标识
    device: str                    # 库内精确器件名（用于 search 精确定位）
    role: str                      # buck_ic / ldo / cap / ind / res
    lcsc: Optional[str] = None     # 立创料号
    params: Optional[str] = None   # 实测 description 原文
    pins: Optional[dict] = None    # 实测引脚名 → 引脚号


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
    ),
    # 电容：参数完整
    "cap_100n_0603": DeviceEntry(
        key="cap_100n_0603",
        device="CC0603KRX7R9BB104",
        role="cap",
        lcsc=None,
        params="容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;",
        pins={"1": 1, "2": 2},   # 实测 pinName 就是 "1"/"2"
    ),
    # 10µF 电容：库内存在，取不到参数（无法校验 ESR）
    "cap_10u": DeviceEntry(
        key="cap_10u",
        device="CL21A106KPFNNNE",
        role="cap",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
    ),
    # 4.7µF 电容：库内存在，取不到参数
    "cap_4u7": DeviceEntry(
        key="cap_4u7",
        device="CL21A475KPFNNNE",
        role="cap",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
    ),
    # 10µH 电感：库内存在，取不到参数（无法校验饱和电流）
    "ind_10u": DeviceEntry(
        key="ind_10u",
        device="SWPA6045S100MT",
        role="ind",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},
    ),
    # 电感：库内存在，但取不到电气参数（无法校验饱和电流，如实标注）
    "ind_4u7": DeviceEntry(
        key="ind_4u7",
        device="SWPA6045S4R7MT",
        role="ind",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},   # 实测 pinName 就是 "1"/"2"
    ),
    # 电阻：库内存在，取不到参数
    "res_10k_0603": DeviceEntry(
        key="res_10k_0603",
        device="RC0603FR-0710KL",
        role="res",
        lcsc=None,
        params=None,
        pins={"1": 1, "2": 2},   # 实测 pinName 就是 "1"/"2"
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
