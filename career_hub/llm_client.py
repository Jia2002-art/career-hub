"""OpenAI 兼容 chat.completions 客户端（仅标准库，支持 function calling 与流式输出）。

面向 DeepSeek / 通义 / 智谱 / Kimi / 本地 Ollama 等国产与兼容端点。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

from .llm_config import LLMConfig


class LLMError(RuntimeError):
    """模型调用失败（配置缺失、网络错误、服务端报错等）。"""


class LLMClient:
    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _endpoint(self) -> str:
        base = self.config.base_url.rstrip("/")
        return base if base.endswith("/chat/completions") else base + "/chat/completions"

    def _post(self, body: dict[str, Any], accept: str = "application/json") -> Any:
        cfg = self.config
        if not cfg.is_ready:
            raise LLMError("尚未配置模型 API Key，请在「对话」页点击「模型配置」填写（或用环境变量 CAREER_HUB_LLM_API_KEY）")
        req = urllib.request.Request(
            self._endpoint(),
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + cfg.api_key,
                "Accept": accept,
            },
        )
        try:
            return urllib.request.urlopen(req, timeout=cfg.timeout)
        except urllib.error.HTTPError as exc:
            detail = _http_error_detail(exc)
            raise LLMError(f"模型接口返回 HTTP {exc.code}：{detail}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"无法连接模型接口（{self._endpoint()}）：{exc.reason}；请检查 base_url 与网络") from exc
        except TimeoutError as exc:
            raise LLMError(f"模型接口超时（{int(cfg.timeout)}s），可稍后重试或调大超时") from exc

    def _body(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, stream: bool) -> dict[str, Any]:
        cfg = self.config
        body: dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "stream": stream,
            "temperature": cfg.temperature,
        }
        if tools:
            body["tools"] = _to_openai_tools(tools)
            body["tool_choice"] = "auto"
        return body

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._post(self._body(messages, tools, stream=False)) as resp:
            try:
                payload = json.loads(resp.read().decode("utf-8"))
            except json.JSONDecodeError as exc:
                raise LLMError("模型接口返回的不是合法 JSON，请检查 base_url 是否指向 OpenAI 兼容端点") from exc
        try:
            choice = payload["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("模型响应结构异常：" + json.dumps(payload, ensure_ascii=False)[:400]) from exc
        return _build_result(
            str(message.get("content") or "").strip(),
            message.get("tool_calls") or [],
            choice.get("finish_reason"),
            payload.get("usage"),
        )

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """流式调用 chat.completions：逐块回调正文 delta，并把分片 tool_calls 拼回完整结构。"""
        content_parts: list[str] = []
        raw_calls: dict[int, dict[str, Any]] = {}
        finish_reason = ""
        usage: dict[str, Any] = {}
        with self._post(self._body(messages, tools, stream=True), accept="text/event-stream") as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk.get("usage"), dict):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0] or {}
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                if piece:
                    content_parts.append(piece)
                    if on_delta:
                        on_delta(piece)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index") or 0)
                    slot = raw_calls.setdefault(idx, {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    })
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
        return _build_result("".join(content_parts), [raw_calls[i] for i in sorted(raw_calls)], finish_reason, usage)


def _build_result(
    content: str,
    raw_calls: list[dict[str, Any]],
    finish_reason: Any,
    usage: Any,
) -> dict[str, Any]:
    calls: list[dict[str, Any]] = []
    for item in raw_calls:
        fn = item.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except (json.JSONDecodeError, TypeError, ValueError):
            args = {}
        if not isinstance(args, dict):
            args = {}
        calls.append({
            "id": str(item.get("id") or ""),
            "name": str(fn.get("name") or ""),
            "arguments": args,
            "raw_arguments": raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False),
        })
    return {
        "content": content.strip(),
        "tool_calls": calls,
        "finish_reason": str(finish_reason or ""),
        "usage": usage or {},
    }


def _to_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 MCP 风格工具定义转换为 OpenAI / DeepSeek 要求的 function tools 格式。"""
    out: list[dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            out.append(tool)
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        params = fn.get("parameters") or fn.get("inputSchema") or {"type": "object", "properties": {}}
        out.append({
            "type": "function",
            "function": {
                "name": str(fn.get("name") or ""),
                "description": str(fn.get("description") or ""),
                "parameters": params,
            },
        })
    return out


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace")
        data = json.loads(body)
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or body[:300])
        if isinstance(err, str):
            return err
        return body[:300]
    except Exception:
        return "（无响应正文）"
