"""
统一 HTTP 客户端 — 封装所有 LLM API 调用的公共逻辑。

职责：
  - URL 拼接（智能匹配多种 API 地址格式）
  - 请求构建（headers、认证、User-Agent）
  - SSL 上下文（允许自签名证书）
  - 同步调用 call() / 异步分发 dispatch_async()
  - 错误详情提取
  - JSON 解析容错 + 大脑决策解析

所有 ChatService 的 API 方法都通过此类完成实际 HTTP 通信。
"""
import json
import ssl
import threading
import logging
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════
#  ApiClient
# ══════════════════════════════════════════════════════════════════════

class ApiClient:
    """OpenAI 兼容的 chat/completions HTTP 客户端。

    用法::

        client = ApiClient(api_url="https://api.openai.com/v1",
                           api_key="sk-...", model="gpt-3.5-turbo",
                           no_think=True)
        result = client.call([
            {"role": "system", "content": "..."},
            {"role": "user", "content": "..."}
        ])
    """

    def __init__(self, api_url: str, api_key: str, model: str,
                 no_think: bool = True, timeout: int = 120):
        self._api_url = api_url.strip().rstrip("/") if api_url else ""
        self._api_key = api_key.strip() if api_key else ""
        self._model = model.strip() if model else "gpt-3.5-turbo"
        self._no_think = bool(no_think)
        self._timeout = timeout

    # ── URL ──────────────────────────────────────────────────────

    def build_url(self) -> str:
        """智能拼接完整 API URL。

        支持格式：
          - https://api.openai.com/v1               → .../v1/chat/completions
          - https://newapi.nekotick.org              → .../v1/chat/completions
          - https://api.klong.lat/v1/chat/completions → 原样使用
        """
        url = self._api_url
        if "/chat/completions" in url:
            return url
        if url.endswith("/v1"):
            return url + "/chat/completions"
        if "/v1/" in url:
            return url.rstrip("/") + "/chat/completions"
        return url + "/v1/chat/completions"

    # ── Request Building ─────────────────────────────────────────

    def _build_body(self, messages: list[dict], *,
                    max_tokens: int = 400,
                    temperature: float = 0.8,
                    stream: bool = False) -> dict:
        """构建请求体 JSON。"""
        body: dict = {
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": stream,
        }
        if self._no_think:
            body["no_think"] = True
        return body

    def _build_request(self, body: dict) -> Request:
        """构建带完整 headers 的 urllib Request。"""
        url = self.build_url()
        data = json.dumps(body).encode("utf-8")
        req = Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
            req.add_header("x-api-key", self._api_key)
        req.add_header("User-Agent", "DesktopPet/1.0")
        return req

    def _ssl_context(self):
        """返回宽松的 SSL 上下文（允许自签名证书）。"""
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    # ── Core HTTP Call (synchronous) ─────────────────────────────

    def call(self, messages: list[dict], *,
             max_tokens: int = 400,
             temperature: float = 0.8) -> dict:
        """执行一次同步 API 调用。

        Returns:
            解析后的完整 JSON 响应 dict（包含 choices 等字段）。

        Raises:
            Exception: 网络错误、HTTP 错误、JSON 解析错误。
        """
        body = self._build_body(messages,
                                max_tokens=max_tokens,
                                temperature=temperature)
        req = self._build_request(body)

        # 打印完整提示词
        print("\n" + "="*60)
        print("【发送给大模型的提示词】")
        print("="*60)
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            print(f"\n[{role.upper()}]")
            print(content)
        print("="*60)

        ctx = self._ssl_context()
        with urlopen(req, timeout=self._timeout, context=ctx) as resp:
            raw_bytes = resp.read()
            raw = raw_bytes.decode("utf-8")

            if not raw.strip():
                preview = raw_bytes[:200].decode("utf-8", errors="replace")
                raise Exception(
                    f"API 返回空内容 (HTTP {resp.status})。原始响应: {preview}"
                )

            result = _safe_json_parse(raw, self.build_url())

        content = (result.get("choices", [{}])[0]
                   .get("message", {}).get("content", ""))

        print("\n" + "="*60)
        print("【大模型输出的完整content】")
        print("="*60)
        print(content)
        print("="*60)

        return result

    # ── Async Dispatch ───────────────────────────────────────────

    def dispatch_async(self, messages: list[dict],
                       callback,
                       max_tokens: int = 400,
                       temperature: float = 0.8) -> None:
        """在 daemon 线程中执行 call()。

        callback 在后台线程中调用，签名: callback(result, error)
          - 成功: callback(parsed_dict, None)
          - 失败: callback(None, error_string)

        调用方需使用 Qt signals 将回调桥接到 GUI 线程。
        """
        def _work():
            try:
                result = self.call(messages,
                                   max_tokens=max_tokens,
                                   temperature=temperature)
                callback(result, None)
            except Exception as e:
                callback(None, str(e))

        threading.Thread(target=_work, daemon=True).start()

    # ── Error Detail ─────────────────────────────────────────────

    def extract_error_detail(self, error: Exception) -> str:
        """从 HTTPError 中提取 API 返回的详细错误信息。

        尝试读取响应体中的 error.message 字段，
        失败时回退到 Exception 的字符串表示。
        """
        err_msg = str(error)
        body_bytes = getattr(error, 'fp', None)
        if body_bytes is None and hasattr(error, 'read'):
            body_bytes = error
        if body_bytes is not None:
            try:
                raw = body_bytes.read()
                err_body = json.loads(raw.decode("utf-8"))
                detail = (err_body.get("error") or {}).get("message", "")
                if not detail:
                    detail = err_body.get("message", "")
                if detail:
                    err_msg = f"{err_msg} — {detail}"
            except Exception:
                pass
        return err_msg


# ══════════════════════════════════════════════════════════════════════
#  JSON 解析工具
# ══════════════════════════════════════════════════════════════════════

def _safe_json_parse(raw_text: str, url: str = "") -> dict:
    """安全解析 JSON，失败时附带原始响应预览。"""
    if not raw_text or not raw_text.strip():
        raise Exception(f"API 返回了空响应 (URL: {url})")
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        preview = raw_text[:500]
        raise Exception(
            f"API 返回了非 JSON 格式的内容:\n{preview}"
        ) from None


def _parse_brain_json(text: str) -> dict | None:
    """从 LLM 回复中提取 JSON 决策，带容错。

    1. 先尝试直接解析整个文本
    2. 失败则提取最后一个 {...} 块（推理模型会在前面复述模板）
    3. 解析成功后做 normalize + validate
    """
    import re

    # 1. 直接解析
    try:
        result = json.loads(text)
        result = _normalize_brain_decision(result)
        _validate_brain_decision(result)
        return result
    except (json.JSONDecodeError, ValueError) as e:
        pass  # 继续尝试其他方法

    # 2. 提取最后一个 {...} 块
    matches = list(re.finditer(r'\{(?:[^{}]|\{[^{}]*\})*\}', text))
    if matches:
        try:
            result = json.loads(matches[-1].group(0))
            result = _normalize_brain_decision(result)
            _validate_brain_decision(result)
            return result
        except (json.JSONDecodeError, ValueError) as e:
            pass  # 继续尝试其他方法

    return None


def _normalize_brain_decision(d: dict) -> dict:
    """将 LLM 输出的任意 JSON 收敛到规范格式。

    规范格式:
      {"thought":"...","type":"talk","msg":"..."}

    LLM 经常不跟提示词走，会随机用 action/message/content/text 等字段名。
    这里的策略是：只要能从 dict 里提取出一段文字，就当 talk 处理。
    """
    if not isinstance(d, dict):
        return d

    # ── 1. 解析 type ──
    if "type" in d and d["type"] == "talk":
        pass  # 已经是规范格式
    elif "action" in d:
        act = str(d.pop("action")).lower()
        if act in ("speak", "talk", "say", "message", "chat", "reply", "notify"):
            d["type"] = "talk"
        else:
            d["type"] = "talk"  # 未知 action 也当 talk
    else:
        d["type"] = "talk"

    # ── 2. 提取消息文字 ──
    _text_keys = ("msg", "message", "content", "text", "reply", "say", "response")
    if "msg" not in d:
        for k in _text_keys:
            if k in d and isinstance(d[k], str) and d[k].strip():
                d["msg"] = str(d.pop(k)).strip()
                break
        else:
            d["msg"] = ""

    # ── 3. 补齐缺失字段 ──
    if "thought" not in d:
        d["thought"] = d.get("reasoning", d.get("think", ""))

    return d


def _validate_brain_decision(d: dict):
    """验证决策 dict 的基本结构，无效则抛出 ValueError。

    规范格式:
    - talk: {"thought":"...","type":"talk","msg":"..."}
    """
    if not isinstance(d, dict):
        raise ValueError("not a dict")
    # 拒绝模板占位符
    thought = d.get("thought", "")
    if thought in ("...", "简短内心想法"):
        raise ValueError("template placeholder thought")
    # type 字段必填
    _type = d.get("type", "")
    if _type != "talk":
        raise ValueError(f"unknown type: {_type}")
    # msg 字段必填
    msg = d.get("msg", "")
    if not msg or not isinstance(msg, str) or msg in ("说的话", "对老大说的话", "问老大的问题"):
        raise ValueError("invalid msg")
