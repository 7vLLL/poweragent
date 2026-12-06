"""把一句自然语言需求解析成结构化规格。

**规则优先，模型兜底**，理由是可复算：

- 「12V 转 3.3V 2A」这类写法有明确模式，正则就能可靠解析，
  不该花一次模型调用，也不该让同样的输入因模型波动得到不同结果；
- 只有规则判不出来（缺输出电压、多个电流、口语化描述）时才调用模型，
  且模型返回的每个字段都要过本地校验（正数、区间顺序、量级合理、置信度阈值）。

模型给的结构不合法时不会「凑合着用」，而是报错并附上模型原始输出，
让用户看到究竟哪一步没对上。宁可让用户改一句需求，也不生成一块参数错的板子。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Optional

from .llm import Budget, LLMConfig, LLMError, chat, extract_json_object

# 全角数字/符号 → 半角，避免「３．３Ｖ」解析不到
_FULLWIDTH = str.maketrans("０１２３４５６７８９．ＶＡ～－", "0123456789.VA~-")

_VOLT_RANGE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:V|v|伏)?\s*(?:~|—|–|至|到|-)\s*(\d+(?:\.\d+)?)\s*(?:V|v|伏)")
_VOLT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:V|v|伏特|伏)")
_AMP = re.compile(r"(\d+(?:\.\d+)?)\s*(?:A|a|安培|安)")

# 「输出/转/到/→」之后出现的电压视为输出电压
# 「到」覆盖「升压到 / 降压到 / 转换到」等写法；先找最靠后的标记位置，再取其后第一个电压，
# 避免依赖标记在元组里的顺序
_OUT_MARKERS = ("输出", "转", "→", "->", "to", "OUT", "out", "得到", "到")

# 没有标记时的方位关键词：只在明确写出方向时才敢推断，否则视为歧义
_UP_WORDS = ("升压", "boost", "Boost", "提高", "抬高")
_DOWN_WORDS = ("降压", "buck", "Buck", "降低", "下拉")

MAX_SANE_VOLT = 1000.0
MAX_SANE_AMP = 200.0


class RequirementError(ValueError):
    """需求无法解析成规格。消息面向用户。"""


@dataclass
class Requirement:
    vin_min: float
    vin_max: float
    vout: float
    iout: float
    source: str = "rule"                 # rule / llm
    confidence: float = 1.0
    assumptions: list[str] = field(default_factory=list)

    def check(self) -> None:
        """规格合理性检查（与 calc 的校验保持同一条底线）。"""
        for name, val in (("最低输入电压", self.vin_min), ("最高输入电压", self.vin_max),
                          ("输出电压", self.vout), ("输出电流", self.iout)):
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise RequirementError(f"{name}不是数值：{val!r}")
            if not math.isfinite(val) or val <= 0:
                raise RequirementError(f"{name}必须为有限正数，收到 {val!r}")
        if self.vin_min > self.vin_max:
            raise RequirementError(
                f"输入电压范围颠倒：{self.vin_min} > {self.vin_max}")
        if self.vin_max > MAX_SANE_VOLT:
            raise RequirementError(f"输入电压 {self.vin_max}V 超出合理范围")
        if self.vout > MAX_SANE_VOLT:
            raise RequirementError(f"输出电压 {self.vout}V 超出合理范围")
        if self.iout > MAX_SANE_AMP:
            raise RequirementError(f"输出电流 {self.iout}A 超出合理范围")

    def summary(self) -> str:
        vin = (f"{self.vin_min:g}V" if self.vin_min == self.vin_max
               else f"{self.vin_min:g}~{self.vin_max:g}V")
        return f"输入 {vin} → 输出 {self.vout:g}V / {self.iout:g}A"


def _normalize(text: str) -> str:
    return (text or "").translate(_FULLWIDTH).strip()


def _distinct(values: list[float], tol: float = 1e-9) -> list[float]:
    out: list[float] = []
    for v in values:
        if not any(abs(v - o) <= tol for o in out):
            out.append(v)
    return out


def _voltage_after_last_marker(body: str) -> Optional[float]:
    """取「最靠后的输出标记」之后的第一个电压。

    不按标记列表顺序查找：文本里可能同时出现「转」和「输出」，
    取最靠后的那个才符合语序（后说的通常是最终结论）。
    """
    positions = [body.rfind(m) for m in _OUT_MARKERS]
    last = max(positions) if positions else -1
    if last == -1:
        return None
    m = _VOLT.search(body[last:])
    return float(m.group(1)) if m else None


def parse_requirement_rules(text: str) -> Optional[Requirement]:
    """规则解析。判不出来返回 None（交给模型或报错），不猜。"""
    body = _normalize(text)
    if not body:
        return None

    currents = [float(m.group(1)) for m in _AMP.finditer(body)]
    # 只有一个电流才敢用；多个电流往往对应「峰值/持续」两种含义，交给模型
    if len({round(c, 6) for c in currents}) != 1:
        return None
    iout = currents[0]

    rng = _VOLT_RANGE.search(body)
    volts_all = [(m.start(), float(m.group(1))) for m in _VOLT.finditer(body)]

    if rng:
        vin_min, vin_max = float(rng.group(1)), float(rng.group(2))
        if vin_min > vin_max:
            vin_min, vin_max = vin_max, vin_min
        span = rng.span()
        # 输出关键字若出现在范围之后，取其后第一个电压；否则取范围之外唯一电压
        tail = body[span[1]:]
        found = _voltage_after_last_marker(tail)
        if found is None:
            others = _distinct([v for p, v in volts_all
                                if not (span[0] <= p < span[1])])
            if len(others) == 1:
                found = others[0]
        if found is None:
            return None
        req = Requirement(vin_min=vin_min, vin_max=vin_max, vout=found, iout=iout,
                          assumptions=[f"把 {vin_min:g}~{vin_max:g}V 视为输入范围"])
        req.check()
        return req

    if len(volts_all) < 2:
        return None

    # 有「输出/转/到」等标记时，取最靠后标记之后的第一个电压
    vout = _voltage_after_last_marker(body)
    note = ""
    if vout is None:
        # 没有标记时**不猜**：早期版本「取较小电压作为输出」，
        # 结果把「3.7-4.2V 升压到 5V」解析成输入 5V → 输出 4.2V，方向正好反了。
        # 只有原文明确写了升/降压方向，才按方向取值；否则交给模型或直接报歧义。
        distinct = _distinct([v for _, v in volts_all])
        if len(distinct) != 2:
            return None
        if any(w in body for w in _UP_WORDS):
            vout = max(distinct)
            note = f"按「升压」方向取较高电压 {vout:g}V 作为输出"
        elif any(w in body for w in _DOWN_WORDS):
            vout = min(distinct)
            note = f"按「降压」方向取较低电压 {vout:g}V 作为输出"
        else:
            return None
    if note:
        pass

    others = [v for p, v in volts_all if abs(v - vout) > 1e-9]
    if not others:
        return None
    vin_candidates = _distinct(others)
    if len(vin_candidates) != 1:
        return None
    vin = vin_candidates[0]

    req = Requirement(vin_min=vin, vin_max=vin, vout=vout, iout=iout,
                      assumptions=([note] if note else [])
                      + [f"输入按固定 {vin:g}V 处理（未给出波动范围）"])
    req.check()
    return req


_LLM_SYSTEM = """你是电源需求解析器。把用户的一句话需求转成 JSON，只输出 JSON，不要解释。

字段（全部必填）：
  vin_min  输入最低电压(V)，数值
  vin_max  输入最高电压(V)，数值；只给一个输入电压时与 vin_min 相同
  vout     输出电压(V)，数值
  iout     输出电流(A)，数值
  confidence 0~1，表示你从原文能确定这些字段的程度
  assumptions 字符串数组，写出你不得不做的假设（例如「未给输入范围，按固定值」）

规则：
- 原文没给的信息不要编造；拿不准就降低 confidence 并在 assumptions 里写明。
- 只输出一行 JSON 对象，不要 Markdown 代码块。"""


def parse_requirement_llm(text: str, config: LLMConfig,
                          budget: Budget | None = None) -> Requirement:
    """模型解析 + 本地校验。任何一项不合规都报错，不降级使用。"""
    result = chat(config, [
        {"role": "system", "content": _LLM_SYSTEM},
        {"role": "user", "content": f"需求原文：{text}"},
    ], temperature=0.0, max_tokens=1200,   # 推理型模型的 reasoning token 也计入预算
        budget=budget)

    if result.finish_reason == "length":
        raise RequirementError(
            f"模型输出被截断（finish_reason=length，推理占用 {result.reasoning_tokens} token）；"
            "请调大 max_tokens 或换非推理模型")

    obj = extract_json_object(result.text)
    if obj is None:
        raise RequirementError(
            "模型没有返回可解析的 JSON，原始输出："
            + result.text[:200].replace("\n", " "))

    def num(key: str) -> float:
        if key not in obj:
            raise RequirementError(f"模型输出缺少字段 {key}：{obj}")
        val = obj[key]
        if isinstance(val, str):
            # 兼容模型把数值写成 "3.3V" 的情况
            m = re.search(r"-?\d+(?:\.\d+)?", val)
            if not m:
                raise RequirementError(f"字段 {key} 不是数值：{val!r}")
            val = float(m.group(0))
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise RequirementError(f"字段 {key} 不是数值：{val!r}")
        return float(val)

    confidence = obj.get("confidence", 1.0)
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence < 0.5:
        raise RequirementError(
            f"模型对这次解析的置信度只有 {confidence:.2f}，说明需求信息不足；"
            f"请补充输入电压范围与输出电流。模型假设：{obj.get('assumptions') or '无'}")

    assumptions = obj.get("assumptions") or []
    if not isinstance(assumptions, list):
        assumptions = [str(assumptions)]

    req = Requirement(vin_min=num("vin_min"), vin_max=num("vin_max"),
                      vout=num("vout"), iout=num("iout"),
                      source="llm", confidence=confidence,
                      assumptions=[str(a) for a in assumptions][:5])
    req.check()
    return req


def parse_requirement(text: str, config: Optional[LLMConfig] = None,
                      budget: Budget | None = None) -> Requirement:
    """规则优先；规则判不出时才用模型；都没有就给出可操作的报错。"""
    req = parse_requirement_rules(text)
    if req is not None:
        return req
    if config is not None:
        return parse_requirement_llm(text, config, budget)
    raise RequirementError(
        f"无法从「{text}」确定输入/输出/电流。请写成「输入12V，输出3.3V，2A」这种形式；"
        "或配置模型凭证后由模型解析（见 `python -m poweragent ask --help`）")
