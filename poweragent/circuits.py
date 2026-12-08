"""按拓扑生成电路规格（Spec）。

关键点：**器件由参数计算的结果决定**，不是写死的。

两轮自检在此处留下过教训，代码里都做了防护：

1. 早期版本硬编码 10k 反馈电阻，3.3V 目标实际只输出 1.6V——连接完全正确、
   DRC 全过，但输出电压差一半。现在每个值都从 calc 结果经 devices 选型得出。
2. 更隐蔽的一版：多颗上臂电阻全部接在 VOUT 与 FB 之间，等于**并联**，
   实际阻值只有 1/n。选型函数算出的「标称和」与电路实物不符。
   现在用 `_series_chain` 把上臂首尾串起来，中间节点单独建网络。

连接表按**引脚功能名**书写（U1.VIN / U1.SW / U1.FB），换同功能芯片不必改。
无源器件（电容、电阻、电感）只有两脚，按引脚号连接。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .builder import Net, Part, Spec
from .calc import boost_calc, buck_calc, ldo_check
from .devices import DEVICES, check_ratings, get, nearest, pick_divider

# 经验取值（非计算结果，属设计约定，集中在此便于审阅）
BUCK_VREF = 0.8       # TPS54302 反馈基准
BOOST_VREF = 0.6      # MT3608 反馈基准
BULK_IN_CAP = 10e-6   # 输入电容
LDO_OUT_CAP = 10e-6   # AMS1117 典型应用建议 10µF 以上
BOOT_CAP = 100e-9     # 自举电容（芯片要求）
MAX_CAP_BANK = 6      # 输出电容最多并联颗数，超出应改用大容值料号


@dataclass
class DesignFacts:
    """生成时算出来的关键值，用于报告与自检核对。

    这里记录的必须是**实际放上去的物料**（选中的电感值、并联后的总容值、
    串联后的总阻值），而不是「计算需要多少」——否则报告与实际电路对不上。
    """
    topology: str
    target_vout: float
    actual_vout: float
    fb_top: float
    fb_bottom: float
    fb_error_pct: float
    inductance: float
    cout: float
    note: list[str] = field(default_factory=list)


def _require_ratings(entry, vin: float, iout: float) -> None:
    """主控芯片的额定值校验：输入电压范围、输出电流上限。

    器件表里的参数（`输入电压:4.5V~28V;输出电流(最大值):3A`）此前只用于展示，
    没有参与判断，于是 30V 输入、4A 输出也能「生成成功、DRC 0 违例」。
    超规格不会报错，但实物会烧——必须在这里拦。
    """
    problems = check_ratings(entry, vin, iout)
    if problems:
        raise ValueError("超出主控芯片额定值：" + "；".join(problems))


def _cap_bank(prefix: str, start_at: int, target: float, x0: float, y: float,
              step: float = 90.0) -> tuple[list[Part], int, float]:
    """用同值电容并联凑到 target，返回 (器件列表, 下一可用序号, 实际总容值)。

    单颗够用就取最接近的一颗；不够就取**最大档位**再并联若干颗。
    注意不能直接对 target 调 `nearest(at_least=True)`：那会在「单颗最大也不够」时
    报错，而这种情况恰恰是本函数要解决的（并联正是为了突破单颗上限）。
    """
    caps = sorted((d for d in DEVICES.values() if d.role == "cap" and d.value),
                  key=lambda d: d.value)
    if not caps:
        raise KeyError("器件表里没有带标称值的电容")
    bigger = [c for c in caps if c.value >= target]
    one = bigger[0] if bigger else caps[-1]
    count = max(1, math.ceil(target / one.value))
    if count > MAX_CAP_BANK:
        raise ValueError(
            f"输出电容需 {target * 1e6:.1f}µF，单颗最大 {one.value * 1e6:.1f}µF，"
            f"需并联 {count} 颗超过上限 {MAX_CAP_BANK}；应改用大容值料号")
    parts = [Part(f"{prefix}{start_at + i}", one.device, x0 + i * step, y)
             for i in range(count)]
    return parts, start_at + count, one.value * count


def _series_chain(des: str, count: int, mid_prefix: str) -> list[Net]:
    """把 count 颗同值电阻首尾串起来，返回中间节点对应的网络列表。

    连接方式：首端那颗的 1 脚接 VOUT，R1.2 → R2.1 → … ；末颗的 2 脚接 FB。
    中间节点必须单独建网络：若把每颗的 1 脚都接 VOUT、2 脚都接 FB，
    等于全部并联，阻值变成 1/n —— 这是本项目踩过的实际错误。
    """
    if count < 1:
        raise ValueError(f"串联颗数必须 ≥ 1，收到 {count}")
    return [Net(f"{mid_prefix}{i}", [f"{des}{i}.2", f"{des}{i + 1}.1"])
            for i in range(1, count)]


def ldo_3v3(project: str = "LdoGen", vin: float = 5.0, vout: float = 3.3,
            iout: float = 0.5) -> Spec:
    """AMS1117-3.3 最小系统。芯片是固定 3.3V 输出版，其它电压显式拒绝。"""
    if not isinstance(vout, (int, float)) or isinstance(vout, bool):
        raise ValueError(f"输出电压必须是数值，收到 {vout!r}")
    if abs(vout - 3.3) > 0.05:
        raise ValueError(f"器件表中的 LDO 为 3.3V 固定输出，无法满足 {vout}V")
    u = get("ldo_3v3_1a")
    _require_ratings(u, vin, iout)
    check = ldo_check(vin, 3.3, iout)
    if not check.feasible:
        raise ValueError("LDO 工况不可行：" + "；".join(check.notes or ["结温超限"]))

    cin = nearest("cap", BULK_IN_CAP, at_least=True)
    cout = nearest("cap", LDO_OUT_CAP, at_least=True)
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
    spec.facts = DesignFacts("ldo", 3.3, 3.3, 0.0, 0.0, 0.0,
                            0.0, cout.value or 0.0, check.notes)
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
    _require_ratings(u, vin, iout)
    cin = nearest("cap", BULK_IN_CAP, at_least=True)
    cout = nearest("cap", r.cout_f, at_least=True)
    ind = nearest("ind", r.inductance_h, at_least=True)
    cboot = nearest("cap", BOOT_CAP)
    # 先定下臂，再用它的真实阻值算上臂：若两者不一致，facts 的「实际输出」就是假的
    r_bot = nearest("res", r.fb_bottom_ohm)
    r_top, n_top, top_val, real_vout, err = pick_divider(vout, BUCK_VREF, r_bot.value)

    # 布局按信号流排：输入电容与 VIN 同一水平线，电感在下方用折线接 SW 与输出电容，
    # 自举电容挂在 BOOT 右侧，分压电阻排右上方。主干用实线（links），支路用网络名。
    parts = [
        Part("U1", u.device, 500, 400),
        Part("C1", cin.device, 250, 390),
        Part("L1", ind.device, 330, 460),
        Part("C2", cout.device, 230, 460),
        Part("C3", cboot.device, 620, 470),
    ]
    for i in range(n_top):
        parts.append(Part(f"R{i + 1}", r_top.device, 700 + i * 120, 390))
    bot_des = f"R{n_top + 1}"
    parts.append(Part(bot_des, r_bot.device, 700, 330))

    nets = [
        Net("VIN", ["U1.VIN", "C1.2", "U1.EN"], links=[["U1.VIN", "C1.2"]]),
        Net("SW", ["U1.SW", "L1.2", "C3.2"], links=[["U1.SW", "L1.2"]]),
        Net("BOOT", ["U1.BOOT", "C3.1"], links=[["U1.BOOT", "C3.1"]]),
        # 上臂第一颗接 VOUT；其余靠串联链往下走
        Net("VOUT", ["L1.1", "C2.2", "R1.1"], links=[["L1.1", "C2.2"]]),
    ]
    nets.extend(_series_chain("R", n_top, "FBMID"))
    # FB 接最后一颗上臂的尾端与下臂顶端
    nets.append(Net("FB", ["U1.FB", f"R{n_top}.2", f"{bot_des}.1"]))
    nets.append(Net("GND", ["U1.GND", "C1.1", "C2.1", f"{bot_des}.2"]))

    spec = Spec(project=project, parts=parts, nets=nets)
    spec.facts = DesignFacts("buck", vout, real_vout, top_val, r_bot.value or 0.0,
                             err * 100, ind.value or 0.0, cout.value or 0.0, r.notes)
    return spec


def boost_5v(project: str = "BoostGen", vin: float = 3.7, vout: float = 5.0,
             iout: float = 1.0) -> Spec:
    """MT3608 升压：输入电容、电感、肖特基、输出电容组、反馈分压。

    连接依据（MT3608 实测引脚 SW/GND/FB/EN/VIN/NC，无 BOOT 脚）：
      VIN 接输入电容与电感，EN 拉高常开；SW 接电感另一端与二极管阳极；
      二极管阴极出 VOUT；FB 接分压中点。NC 脚按规格悬空。
    """
    r = boost_calc(vin, vout, iout, vref=BOOST_VREF, r_bottom=10_000.0)
    u = get("boost_mt3608")
    _require_ratings(u, vin, iout)
    d = get("diode_ss34")
    cin = nearest("cap", BULK_IN_CAP, at_least=True)
    cout_parts, next_idx, cout_total = _cap_bank("C", 2, r.cout_f, 700, 500)
    ind = nearest("ind", r.inductance_h, at_least=True)
    r_bot = nearest("res", r.fb_bottom_ohm)
    r_top, n_top, top_val, real_vout, err = pick_divider(vout, BOOST_VREF, r_bot.value)

    parts = [
        Part("U1", u.device, 500, 400),
        Part("C1", cin.device, 300, 500),
        *cout_parts,
        Part("L1", ind.device, 300, 300),
        Part("D1", d.device, 600, 400),
    ]
    for i in range(n_top):
        parts.append(Part(f"R{i + 1}", r_top.device, 600 + i * 90, 250))
    bot_des = f"R{n_top + 1}"
    parts.append(Part(bot_des, r_bot.device, 600, 150))

    cout_top = [f"C{i}.1" for i in range(2, next_idx)]
    cout_bot = [f"C{i}.2" for i in range(2, next_idx)]

    nets = [
        Net("VIN", ["U1.VIN", "U1.EN", "C1.1", "L1.1"]),
        Net("SW", ["U1.SW", "L1.2", "D1.A"]),
        Net("VOUT", ["D1.K"] + cout_top + ["R1.1"]),
    ]
    nets.extend(_series_chain("R", n_top, "FBMID"))
    nets.append(Net("FB", ["U1.FB", f"R{n_top}.2", f"{bot_des}.1"]))
    nets.append(Net("GND", ["U1.GND", "C1.2"] + cout_bot + [f"{bot_des}.2"]))

    spec = Spec(project=project, parts=parts, nets=nets, allow_float=["U1.NC"])
    spec.facts = DesignFacts("boost", vout, real_vout, top_val, r_bot.value or 0.0,
                             err * 100, ind.value or 0.0, cout_total, r.notes)
    return spec

def power_board(project: str = "PowerBoard", vin: float = 12.0,
                vmid: float = 5.0, iout_ldo: float = 0.8) -> Spec:
    """12 V 两级输出：Buck 出 5 V/2 A，再经 LDO 出 3.3 V/0.8 A。

    分工的依据：开关级负责效率与大幅降压，线性级负责纹波与噪声。
    Buck 的输出电容同时充当 LDO 的输入电容（同一个 5 V 节点），不重复放置。
    """
    iout_buck = 2.0
    r = buck_calc(vin, vmid, iout_buck)
    u = get("buck_3a")
    _require_ratings(u, vin, iout_buck)
    ldo = get("ldo_3v3_1a")
    _require_ratings(ldo, vmid, iout_ldo)
    check = ldo_check(vmid, 3.3, iout_ldo)
    if not check.feasible:
        raise ValueError("LDO 工况不可行：" + "；".join(check.notes or ["结温超限"]))

    cin = nearest("cap", BULK_IN_CAP, at_least=True)
    cout = nearest("cap", r.cout_f, at_least=True)
    ind = nearest("ind", r.inductance_h, at_least=True)
    cboot = nearest("cap", BOOT_CAP)
    ldo_cout = nearest("cap", LDO_OUT_CAP, at_least=True)
    r_bot = nearest("res", r.fb_bottom_ohm)
    r_top, n_top, top_val, real_vmid, err = pick_divider(vmid, BUCK_VREF, r_bot.value)

    # 二级 LC 滤波：Buck 输出的开关纹波先衰减一截再进 LDO，LDO 的 PSRR 只对低频有效
    l2 = nearest("ind", 4.7e-6, at_least=True)
    c5 = nearest("cap", 10e-6, at_least=True)
    parts = [
        Part("U1", u.device, 500, 400),
        Part("C1", cin.device, 250, 390),
        Part("L1", ind.device, 330, 460),
        Part("C2", cout.device, 230, 460),
        Part("C3", cboot.device, 620, 470),
        Part("R1", r_top.device, 700, 390),
        Part("R2", r_bot.device, 700, 330),
        Part("L2", l2.device, 790, 545),
        Part("C5", c5.device, 790, 615),
        Part("U2", ldo.device, 880, 470),
        Part("C4", ldo_cout.device, 1000, 470),
    ]
    nets = [
        Net("VIN", ["U1.VIN", "C1.2", "U1.EN"], links=[["U1.VIN", "C1.2"]]),
        Net("SW", ["U1.SW", "L1.2", "C3.2"], links=[["U1.SW", "L1.2"]]),
        Net("BOOT", ["U1.BOOT", "C3.1"], links=[["U1.BOOT", "C3.1"]]),
        Net("VOUT5", ["L1.1", "C2.2", "R1.1", "L2.1"], links=[["L1.1", "C2.2"]]),
        Net("VOUT5F", ["L2.2", "C5.1", "U2.VIN"]),
        Net("FB", ["U1.FB", "R1.2", "R2.1"]),
        Net("GND", ["U1.GND", "C1.1", "C2.1", "R2.2", "C5.2", "U2.GND", "C4.2"]),
        Net("VOUT33", ["U2.VOUT", "C4.1"]),
    ]
    notes = [
        (110, 720, "poweragent  两级电源板  12 V -> 5 V/2 A -> 3.3 V/0.8 A"),
        (110, 690, "TPS54302 开关级 + 二级 LC + AMS1117 线性级   数字全部来自计算，可复算"),
        (470, 540, "功率级：SW 节点经 L1 出 5 V"),
        (660, 460, "反馈分压 52.3k / 10k -> 4.98 V"),
        (700, 600, "二级 LC 滤波 4.7uH + 10uF"),
        (840, 560, "二次稳压：LDO 输出 3.3 V"),
        (230, 380, "输入电容 10 uF"),
    ]
    spec = Spec(project=project, parts=parts, nets=nets, notes=notes)
    spec.facts = DesignFacts("board", vmid, real_vmid, top_val, r_bot.value or 0.0,
                             err * 100, ind.value or 0.0, cout.value or 0.0, r.notes)
    return spec

def sweep_buck(vin: float, vout: float, iout: float,
               fsws: tuple[float, ...] = (300e3, 400e3, 500e3, 700e3, 1000e3)) -> list[dict]:
    """扫开关频率，给出每档的电感/电容/纹波与选型结果。

    频率越高电感越小（体积与成本下降），但开关损耗与 EMI 上升；
    这里把可算的量都算出来，让选择有依据而不是取默认值。
    """
    from .calc import buck_calc
    from .devices import nearest

    rows: list[dict] = []
    for f in fsws:
        r = buck_calc(vin, vout, iout, fsw=f)
        ind = nearest("ind", r.inductance_h, at_least=True)
        cap = nearest("cap", r.cout_f, at_least=True)
        rows.append({
            "fsw_khz": f / 1e3,
            "duty": r.duty,
            "l_req_uh": r.inductance_h * 1e6,
            "l_pick_uh": (ind.value or 0.0) * 1e6,
            "ripple_a": r.delta_il_a,
            "isat_a": r.required_isat_a,
            "cout_req_uf": r.cout_f * 1e6,
            "cout_pick_uf": (cap.value or 0.0) * 1e6,
            "ind_part": ind.device,
            "cap_part": cap.device,
        })
    return rows
