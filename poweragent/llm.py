"""模型调用层：OpenAI 兼容协议，零第三方依赖。

为什么统一到 OpenAI 协议：DeepSeek、Moonshot、智谱、OpenAI、以及本地 Ollama
都提供 `/v1/chat/completions` 兼容端点。一套客户端就能覆盖多家厂商，
换厂商只改环境变量，不动代码——这也是赛道「同一任务实测多家厂商」的加分前提。

安全约定：
- 密钥只从环境变量读取，不写入任何文件、不打印；
- 报错信息里对密钥做脱敏，避免密钥随错误日志外泄；
- 超时与重试有上限，不无限等待。

设计原则（与 calc 一致）：**模型不参与数值计算**。它只做两件事：
把自然语言需求转成结构化字段（且要经本地校验），以及写文字说明。
占空比、电感量、分压电阻一律由 `calc` 的公式算，模型说错了也影响不到数据。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

# 厂商预设：环境变量名 → (默认端点, 默认模型)
PROVIDERS: dict[str, tuple[str, str, str]] = {
    # key: (环境变量, base_url, 默认模型)
    "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com/v1", "deepseek-chat"),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1", "gpt-4o-mini"),
    "moonshot": ("MOONSHOT_API_KEY", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    "zhipu": ("ZHIPU_API_KEY", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    # 本地推理不需要密钥，便于离线验证与不花钱的回归
    "ollama": ("", "http://localhost:11434/v1", "qwen2.5:7b"),
}

# 从文件读密钥：避免把 key 贴进聊天记录或命令行历史。
# 读取顺序：真实环境变量优先，其次是这些文件（先找到的先用）。
DOTENV_FILES = ("POWERAGENT_ENV_FILE", ".env.local", ".env")

_DOTENV: dict[str, str] = {}
_DOTENV_LOADED = False


def load_dotenv() -> dict[str, str]:
    """读取本地 .env 文件，返回解析出的键值。

    格式：每行 `KEY=VALUE`，# 开头为注释，允许行内引号。
    只读三种位置：环境变量 POWERAGENT_ENV_FILE 指定的文件，其次工作目录的
    `.env.local`、`.env`。**不覆盖已存在的真实环境变量**，也不打印值。
    """
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return _DOTENV
    _DOTENV_LOADED = True
    candidates = []
    explicit = os.environ.get("POWERAGENT_ENV_FILE", "").strip()
    if explicit:
        candidates.append(explicit)
    candidates.extend(f for f in DOTENV_FILES[1:] if os.path.exists(f))
    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key and val:
                        _DOTENV.setdefault(key, val)
        except OSError:
            continue
    return _DOTENV


def _getenv(name: str) -> str:
    """环境变量优先，其次 .env 文件。"""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    return load_dotenv().get(name, "").strip()


_ENV_SETUP_HELP = """未找到模型凭证。任选一种方式设置后重试：

  DeepSeek   export DEEPSEEK_API_KEY=sk-...        （默认模型 deepseek-chat）
  OpenAI     export OPENAI_API_KEY=sk-...
  Moonshot   export MOONSHOT_API_KEY=sk-...
  智谱       export ZHIPU_API_KEY=...
  本地 Ollama 无需密钥，先 `ollama serve` 再 `--provider ollama`

通用写法（任意兼容端点）：
  export LLM_API_KEY=...  LLM_BASE_URL=https://your-endpoint/v1  LLM_MODEL=your-model

也可以写进本地文件（不会进版本库）：
  在工作目录建 .env.local，内容一行：DEEPSEEK_API_KEY=sk-...
  该文件名已加入 .gitignore；也可用 POWERAGENT_ENV_FILE 指向任意路径

注意：核心计算与生成**不依赖模型**，只有「自然语言需求解析」和「文字说明」需要它。
"""


class LLMError(RuntimeError):
    """模型调用失败的统一异常。消息面向用户，可直接打印。"""


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    model: str
    api_key: str = ""
    timeout: float = 30.0
    max_retries: int = 1
    provider: str = "generic"

    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"

    def describe(self) -> str:
        """给用户看的配置摘要——只显示模型与端点，绝不显示密钥。"""
        return f"{self.provider} / {self.model} @ {self.base_url}"


@dataclass
class ChatResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    attempts: int = 1
    finish_reason: str = ""      # stop / length / content_filter …
    reasoning_tokens: int = 0    # 推理型模型（如 deepseek-v4-flash）单独计的 token

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def from_env(provider: str = "auto", model: str | None = None) -> LLMConfig:
    """按环境变量构造配置。

    provider=auto 时按 PROVIDERS 顺序取第一个已设置密钥的厂商；
    都没有则尝试通用配置 LLM_API_KEY + LLM_BASE_URL；仍没有就抛出带操作指引的异常。
    """
    if provider != "auto":
        if provider == "generic":
            return _generic_from_env(model)
        if provider not in PROVIDERS:
            raise LLMError(
                f"未知厂商 {provider!r}；可选：{', '.join(PROVIDERS)}、generic")
        env_name, base, default_model = PROVIDERS[provider]
        key = _getenv(env_name) if env_name else ""
        if env_name and not key:
            hint = "" if provider == "ollama" else f"请先 export {env_name}=..."
            raise LLMError(f"厂商 {provider} 需要环境变量 {env_name}。{hint}")
        return LLMConfig(base_url=_getenv("LLM_BASE_URL") or base,
                         model=model or _getenv("LLM_MODEL") or default_model,
                         api_key=key, provider=provider)

    for name, (env_name, base, default_model) in PROVIDERS.items():
        if env_name and _getenv(env_name):
            return LLMConfig(base_url=_getenv("LLM_BASE_URL") or base,
                             model=model or _getenv("LLM_MODEL") or default_model,
                             api_key=_getenv(env_name), provider=name)
    if _getenv("LLM_API_KEY") and _getenv("LLM_BASE_URL"):
        return _generic_from_env(model)
    raise LLMError(_ENV_SETUP_HELP)


def _generic_from_env(model: str | None) -> LLMConfig:
    key = _getenv("LLM_API_KEY")
    base = _getenv("LLM_BASE_URL")
    if not base:
        raise LLMError(_ENV_SETUP_HELP)
    return LLMConfig(base_url=base, model=model or _getenv("LLM_MODEL") or "",
                     api_key=key, provider="generic")


def _redact(text: str, key: str) -> str:
    """错误信息脱敏：任何位置出现密钥都替换掉。"""
    if key and key in text:
        text = text.replace(key, "***")
    return text


def chat(config: LLMConfig, messages: list[dict[str, str]],
         temperature: float = 0.0, max_tokens: int = 800) -> ChatResult:
    """调用对话补全接口，返回文本与 token 用量。

    只对「网络错误、429、5xx」做最多 `max_retries` 次重试；4xx 属于请求本身有问题，
    重试没有意义，直接报出可读原因。
    """
    if not messages:
        raise LLMError("messages 不能为空")
    if not config.model:
        raise LLMError("未指定模型名；请设置 LLM_MODEL 或使用 --model")

    body = json.dumps({"model": config.model, "messages": messages,
                       "temperature": temperature, "max_tokens": max_tokens,
                       "stream": False}).encode("utf-8")
    headers = {"Content-Type": "application/json",
               "Accept": "application/json",
               "User-Agent": "poweragent/0.1"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    last_error = ""
    for attempt in range(1, config.max_retries + 2):
        req = urllib.request.Request(config.endpoint(), data=body, headers=headers,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=config.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return _parse_response(raw, attempt)
        except urllib.error.HTTPError as exc:
            detail = _read_error_body(exc)
            last_error = _redact(f"HTTP {exc.code}：{detail}", config.api_key)
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if not retryable or attempt > config.max_retries:
                raise LLMError(_http_hint(exc.code, last_error)) from None
            time.sleep(0.5 * attempt)
        except urllib.error.URLError as exc:
            last_error = f"网络错误：{exc.reason}"
            if attempt > config.max_retries:
                raise LLMError(f"连接模型服务失败（{config.base_url}）：{exc.reason}") from None
            time.sleep(0.5 * attempt)
        except TimeoutError:
            last_error = f"请求超时（{config.timeout}s）"
            if attempt > config.max_retries:
                raise LLMError(f"模型响应超时（{config.timeout}s），可尝试调大超时或换更快的模型") from None
            time.sleep(0.5 * attempt)
    raise LLMError(last_error or "未知错误")


def _read_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8", errors="replace")[:400]
    except Exception:  # noqa: BLE001 - 读不到正文时不影响主错误信息
        return exc.reason or ""


def _http_hint(code: int, detail: str) -> str:
    if code in (401, 403):
        return (f"鉴权失败（HTTP {code}）：请检查 API key 是否正确、是否有该模型权限。"
                f"若这把 key 来自其他平台（如阿里云百炼、火山方舟、自建网关），"
                f"需同时设置 LLM_BASE_URL 指向该平台的 OpenAI 兼容地址。{detail}")
    if code == 404:
        return f"端点或模型不存在（HTTP 404）：请检查 base_url 与模型名是否匹配。{detail}"
    if code == 429:
        return f"触发限流（HTTP 429）：稍后重试或降低调用频率。{detail}"
    return f"模型调用失败（HTTP {code}）：{detail}"


def _parse_response(raw: str, attempt: int) -> ChatResult:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise LLMError(f"模型返回的不是 JSON：{raw[:200]}") from None
    if not isinstance(payload, dict):
        raise LLMError(f"模型返回结构异常：{raw[:200]}")
    choices = payload.get("choices") or []
    if not choices:
        err = payload.get("error") or payload
        raise LLMError(f"模型未返回 choices：{json.dumps(err, ensure_ascii=False)[:200]}")
    message = choices[0].get("message") or {}
    content = message.get("content")
    finish = str(choices[0].get("finish_reason") or "")
    usage = payload.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    reasoning = int(details.get("reasoning_tokens") or 0)
    if not isinstance(content, str) or not content.strip():
        if message.get("reasoning_content"):
            raise LLMError(
                "模型把 token 预算全部用于推理，未产出正文；请调大 max_tokens"
                f"（本次推理已用 {reasoning} token，finish_reason={finish or '未知'}）")
        raise LLMError("模型返回了空内容")
    return ChatResult(text=content.strip(),
                      prompt_tokens=int(usage.get("prompt_tokens") or 0),
                      completion_tokens=int(usage.get("completion_tokens") or 0),
                      attempts=attempt, finish_reason=finish, reasoning_tokens=reasoning)


def extract_json_object(text: str) -> Optional[dict[str, Any]]:
    """从模型输出里取出 JSON 对象。

    模型常把 JSON 包在 ```json 代码块或说明文字里；这里从首个 `{` 起逐个尝试解码，
    失败返回 None——调用方据此判定「模型没给出可用结构」，而不是猜。
    """
    decoder = json.JSONDecoder()
    idx = text.find("{")
    while idx != -1:
        try:
            obj, _ = decoder.raw_decode(text[idx:])
        except json.JSONDecodeError:
            idx = text.find("{", idx + 1)
            continue
        if isinstance(obj, dict):
            return obj
        idx = text.find("{", idx + 1)
    return None
