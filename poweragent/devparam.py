"""立创器件参数解析。

数据来源：嘉立创EDA 的 `lib_Device.getByLcscIds([...])` 返回的 description 字段，
形如 `输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1A;电源纹波抑制比(PSRR):72dB@(120Hz);输出类型:固定;`

实测（JLCEDA Pro 4.1.78）三条样本：

    AMS1117-3.3_C6186        输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1A;PSRR:72dB@(120Hz);输出类型:固定;
    AMS1117-3.3V_C5205141    输出极性:正极;工作电压:15V;输出电压:3.3V;输出电流:1.2A;PSRR:-;输出类型:固定;
    CC0603KRX7R9BB104        容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;

注意两点：
1. 参数只出现在带立创料号（C 编号）的器件上，普通库器件 description 为空；
2. 键名是中文、随品类变化，没有统一 schema，因此按“键 → 原始字符串”保存，
   再做数值提取，不强行映射成固定字段。
"""

from __future__ import annotations

import re
from typing import Optional

# 单位前缀 → 倍率。注意 m 是毫，M 是兆，必须区分大小写。
_UNIT_SCALE = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
    "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9,
}

_QUANTITY = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*([a-zA-ZµμΩ]*)\s*$")


def parse_description(desc: str) -> dict[str, str]:
    """把 `键:值;键:值;` 拆成字典。

    值里可能含冒号（如 `温度系数:X7R`），所以只按第一个冒号切分；
    也可能含分号之外的括号内容，故按分号切分即可。
    """
    out: dict[str, str] = {}
    if not desc:
        return out
    for part in desc.split(";"):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip()
        v = v.strip()
        if k:
            out[k] = v
    return out


def parse_quantity(text: str) -> Optional[tuple[float, str]]:
    """把 `3.3V` / `100nF` / `4.7uH` / `1.2A` 解析为 (数值, 单位)。

    无单位时返回 (数值, "")。无法解析返回 None。
    单位前缀会换算到基准单位：`100nF` → (1e-07, "F")，`4.7uH` → (4.7e-06, "H")。
    """
    if not text:
        return None
    m = _QUANTITY.match(text.strip())
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if not unit:
        return num, ""
    # Ω 单独处理：Ω / kΩ / MΩ
    if unit.endswith("Ω") or unit.endswith("R"):
        prefix = unit[:-1] if unit not in ("Ω", "R") else ""
        scale = _UNIT_SCALE.get(prefix, 1.0) if prefix else 1.0
        return num * scale, "Ω"
    prefix, base = unit[0], unit[1:]
    if prefix in _UNIT_SCALE and base:
        return num * _UNIT_SCALE[prefix], base
    return num, unit


def get_param(params: dict[str, str], *keys: str) -> str:
    """按候选键名取原始值，取不到返回空串（键名在不同品类里不一致）。"""
    for k in keys:
        if k in params and params[k]:
            return params[k]
    return ""


def get_quantity(params: dict[str, str], *keys: str) -> Optional[tuple[float, str]]:
    """按候选键名取数值。遇到 `-` 这类占位符返回 None。"""
    raw = get_param(params, *keys)
    if not raw or raw in ("-", "—", "无"):
        return None
    return parse_quantity(raw)


def parse_range(text: str) -> Optional[tuple[float, float]]:
    """把 `4.5V~28V` 解析成 (4.5, 28)；单值 `15V` 视为 (15, 15)。

    占位符 `-` / `—` 返回 None（实测 MT3608 的输出电流就是 `-`，即未给出）。
    电压范围不能直接交给 `parse_quantity`：`~` 不是合法单位字符，整串会解析失败。
    """
    if not text or text.strip() in ("-", "—", "无"):
        return None
    body = text.strip()
    parts = [p for p in re.split(r"[~～]", body) if p.strip()]
    if len(parts) == 2:
        lo = parse_quantity(parts[0])
        hi = parse_quantity(parts[1])
        if lo and hi:
            return (min(lo[0], hi[0]), max(lo[0], hi[0]))
        return None
    if len(parts) == 1:
        q = parse_quantity(parts[0])
        return (q[0], q[0]) if q else None
    return None
