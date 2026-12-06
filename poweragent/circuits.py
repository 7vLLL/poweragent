"""按拓扑生成电路规格（Spec）。

连接关系按**引脚功能名**书写，不按引脚号——库里的引脚名就是功能名
（实测 TPS54302：GND/SW/VIN/FB/EN/BOOT），生成时由 builder 在运行时
从 `getAllPinsByPrimitiveId` 读出 pinName → pinNumber 的映射再解析。
换一颗引脚定义不同的芯片，只要功能名一致就不必改连接表。
"""

from __future__ import annotations

from .builder import Net, Part, Spec
from .devices import get


def ldo_3v3(project: str = "LdoGen") -> Spec:
    """AMS1117-3.3 最小系统：输入电容 + 输出电容，TAB 接 VOUT。"""
    u = get("ldo_3v3_1a")
    cin = get("cap_10u"); cout = get("cap_10u")
    return Spec(
        project=project,
        parts=[
            Part("U1", u.device, 300, 300),
            Part("C1", cin.device, 150, 400),     # 输入 10µF
            Part("C2", cout.device, 450, 400),    # 输出 10µF（AMS1117 典型应用）
        ],
        nets=[
            Net("VIN", ["C1.1", "U1.VIN"]),
            Net("GND", ["C1.2", "U1.GND", "C2.2"]),
            Net("VOUT", ["C2.1", "U1.VOUT"]),   # 实测 VOUT 同时是 2 脚与 4 脚，会一并连上
        ],
    )


def buck_adj(project: str = "BuckGen") -> Spec:
    """TPS54302 降压：输入电容、输出电容、电感、自举电容、反馈分压。

    连接依据（TPS54302 典型应用）：
      VIN  接输入电容与使能
      SW   接电感一端与自举电容一端
      BOOT 接自举电容另一端
      FB   接 R1/R2 分压中点
      VOUT 为电感另一端与输出电容
    """
    u = get("buck_3a")
    cin = get("cap_10u"); cout = get("cap_4u7"); cboot = get("cap_100n_0603")
    ind = get("ind_10u"); res = get("res_10k_0603")
    return Spec(
        project=project,
        parts=[
            Part("U1", u.device, 500, 400),
            Part("C1", cin.device, 300, 500),   # 输入 10µF
            Part("C2", cout.device, 700, 500),  # 输出 4.7µF（计算需 4.55µF）
            Part("L1", ind.device, 300, 300),   # 电感 10µH（计算需 9.38µH）
            Part("C3", cboot.device, 300, 200), # 自举 100nF
            Part("R1", res.device, 600, 300),   # 上分压
            Part("R2", res.device, 600, 200),   # 下分压
        ],
        nets=[
            Net("VIN", ["U1.VIN", "C1.1", "U1.EN"]),
            Net("SW", ["U1.SW", "L1.1", "C3.2"]),
            Net("BOOT", ["U1.BOOT", "C3.1"]),
            Net("VOUT", ["L1.2", "C2.1", "R1.1"]),
            Net("FB", ["U1.FB", "R1.2", "R2.1"]),
            Net("GND", ["U1.GND", "C1.2", "C2.2", "R2.2"]),
        ],
        allow_float=["U1.NC"],   # MT3608 的 NC 脚按规格悬空
    )


def boost_5v(project: str = "BoostGen") -> Spec:
    """MT3608 升压：输入电容、电感、肖特基、输出电容、反馈分压。

    连接依据（MT3608 典型应用）：
      VIN  接输入电容与电感一端，EN 拉高常开
      SW   接电感另一端与二极管阳极
      二极管阴极出 VOUT，接输出电容与分压上端
      FB   接分压中点
    二极管引脚按功能名引用（实测 SS34：1=K 阴极、2=A 阳极）。
    """
    u = get("boost_mt3608")
    cin = get("cap_10u"); cout = get("cap_10u")
    ind = get("ind_10u"); res = get("res_10k_0603"); d = get("diode_ss34")
    return Spec(
        project=project,
        parts=[
            Part("U1", u.device, 500, 400),
            Part("C1", cin.device, 300, 500),   # 输入 10µF
            Part("C2", cout.device, 700, 500),  # 输出电容 1：10µF
            Part("C3", cout.device, 800, 500),  # 输出电容 2：10µF，与 C2 并联共 20µF
            Part("L1", ind.device, 300, 300),   # 电感 10µH
            Part("D1", d.device, 600, 400),
            Part("R1", res.device, 600, 300),
            Part("R2", res.device, 600, 200),
        ],
        nets=[
            Net("VIN", ["U1.VIN", "U1.EN", "C1.1", "L1.1"]),
            Net("SW", ["U1.SW", "L1.2", "D1.A"]),
            # 输出电容并联：计算需 14.8µF，两颗 10µF 并联得 20µF
            Net("VOUT", ["D1.K", "C2.1", "C3.1", "R1.1"]),
            Net("FB", ["U1.FB", "R1.2", "R2.1"]),
            Net("GND", ["U1.GND", "C1.2", "C2.2", "C3.2", "R2.2"]),
        ],
        allow_float=["U1.NC"],   # MT3608 的 NC 脚按规格悬空
    )
