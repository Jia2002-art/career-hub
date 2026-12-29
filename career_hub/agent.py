"""对话 Agent：复用 MCP 工具层做工具循环，写操作一律 HITL 确认。

设计底线：
- 模型只做意图理解、工具选择与结果解释；确定性逻辑（去重、限流、统计、改写、版本管理）全在底层代码。
- 模型看不到 confirm 参数，所有写操作必须由用户在界面上点「确认执行」后才会真正落库。
- 回答只基于工具返回的真实数据，不编造数字、经历或面经内容。
"""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

from .chat_store import ChatStore
from .llm_client import LLMClient, LLMError
from .llm_config import LLMConfig, load_config
from .mcp_server import MCPServer

SYSTEM_PROMPT = """你是 career-hub 的个人求职助手，帮助用户检索面经素材、诊断简历、按风格生成简历、查看投递进展。

规则（必须遵守）：
1. 只依据工具返回的数据回答，不凭记忆或推测编造帖子内容、公司、数字、指标或简历经历。
2. 每个量化结论都要带出处（帖子标题/指纹、规则编号 R01–R08、或统计口径）；信息不足时主动追问，不要硬猜。
3. 回答用中文，简洁分点；不要输出大段未经工具核实的面经或简历正文。
4. 可以直接帮用户审阅、润色、按目标岗位 JD 改写简历，或按风格重排，并保存为新版本：
   - 先用 list_resumes 找到简历，再用 get_resume 读取完整正文（必要时配合 diagnose_resume / list_snippets / build_resume）；
   - 严守底线：不得凭空捏造数字、指标、公司、项目、职责或未出现的技术栈；缺少量化数据时明确列出待补项请用户提供真实数字，或用 `[待补：如耗时从 Xms 降至 Yms]` 标出；
   - 先把关键改写对照（改前 → 改后 + 理由）展示给用户；当用户明确要求直接修改保存或同意改写稿时，调用 save_resume_version（或 create_resume）发起保存，系统会弹出确认卡片，由用户点击确认后才真正写入新版本（历史版本自动保留、支持 diff 对比与回滚）。
5. 所有写工具（采集、导入、画像、投递、简历写入）都会由系统弹出待确认卡片，由用户点击确认后才会执行；你正常发起第一次调用即可，不要让用户回复确认码，也不要声称已经写入成功。
6. 若工具返回 isError 或提示限流/数据不足，如实说明并给可执行建议，不要重复盲目重试。
"""

WRITE_TOOLS = {
    "nowcoder_collect", "import_files", "update_profile", "add_application",
    "advance_application", "create_resume", "save_resume_version", "rollback_resume",
    "fetch_job_sources", "block_company", "update_autofill_profile",
}

EventCallback = Callable[[str, dict[str, Any]], None]


def _parse_json_safe(raw: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def extract_cards_from_tools(
    tool_messages: list[dict[str, Any]],
    reply_text: str = "",
    max_posts: int = 6,
) -> list[dict[str, Any]]:
    """从本轮工具返回中提取可点击跳转的结构化卡片（帖子 / 简历 PDF）。"""
    posts_by_fp: dict[str, dict[str, Any]] = {}
    post_order: list[str] = []
    pdf_cards: list[dict[str, Any]] = []

    def upsert_post(item: dict[str, Any]) -> None:
        fp = str(item.get("fingerprint") or "").strip()
        if not fp:
            return
        if fp not in posts_by_fp:
            posts_by_fp[fp] = {
                "kind": "post",
                "fingerprint": fp,
                "title": str(item.get("title") or "(无标题)").strip(),
                "content_type": str(item.get("content_type") or "").strip(),
                "companies": list(item.get("companies") or [])[:3],
                "tech_stack": list(item.get("tech_stack") or [])[:4],
                "url": str(item.get("url") or "").strip(),
                "percent": int(item.get("percent") or 0),
            }
            post_order.append(fp)
        else:
            cur = posts_by_fp[fp]
            if not cur["url"] and item.get("url"):
                cur["url"] = str(item["url"]).strip()
            if not cur["companies"] and item.get("companies"):
                cur["companies"] = list(item["companies"])[:3]
            if not cur["tech_stack"] and item.get("tech_stack"):
                cur["tech_stack"] = list(item["tech_stack"])[:4]
            if item.get("percent") and int(item["percent"]) > cur["percent"]:
                cur["percent"] = int(item["percent"])

    for tm in tool_messages:
        name = str(tm.get("tool_name") or "")
        data = _parse_json_safe(tm.get("tool_result"))
        if not isinstance(data, dict):
            continue
        if name == "search_posts":
            for it in (data.get("items") or []):
                if isinstance(it, dict):
                    upsert_post(it)
        elif name == "get_post_detail":
            if data.get("fingerprint"):
                upsert_post(data)
        elif name == "get_profile":
            for it in (data.get("top_matches") or []):
                if isinstance(it, dict):
                    upsert_post(it)
        elif name == "export_resume_pdf" and data.get("view_url"):
            pdf_cards.append({
                "kind": "pdf",
                "resume_id": str(data.get("resume_id") or ""),
                "version": int(data.get("version") or 1),
                "title": str(data.get("file_name") or "简历.pdf"),
                "pages": int(data.get("pages") or 1),
                "size": int(data.get("size") or 0),
                "view_url": str(data.get("view_url") or ""),
                "download_url": str(data.get("download_url") or ""),
            })

    # 优先排入正文里明确提到的帖子（按出现顺序），其余按原顺序补齐到上限
    reply_low = (reply_text or "").lower()
    mentioned: list[tuple[int, str]] = []
    others: list[str] = []
    for fp in post_order:
        card = posts_by_fp[fp]
        pos = reply_low.find(fp.lower())
        if pos < 0 and card["title"] and len(card["title"]) >= 4:
            pos = reply_low.find(card["title"][:12].lower())
        if pos >= 0:
            mentioned.append((pos, fp))
        else:
            others.append(fp)
    mentioned.sort(key=lambda x: x[0])
    ordered_fps = [fp for _, fp in mentioned] + others
    cards = [posts_by_fp[fp] for fp in ordered_fps[:max_posts]]
    cards.extend(pdf_cards)
    return cards


def attach_cards_to_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """为历史消息列表中的每条 assistant 消息补齐本轮工具产出的可点击卡片。"""
    turn_tools: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role")
        if role == "user":
            turn_tools = []
        elif role == "tool":
            turn_tools.append(msg)
        elif role == "assistant":
            msg["cards"] = extract_cards_from_tools(turn_tools, str(msg.get("content") or ""))
            turn_tools = []
    return messages


class ChatAgent:
    def __init__(
        self,
        mcp: MCPServer,
        store: ChatStore,
        config: LLMConfig | None = None,
        client: Any = None,
        max_rounds: int = 6,
        max_result_chars: int = 12000,
        history_limit: int = 24,
    ) -> None:
        self.mcp = mcp
        self.store = store
        self.config = config or load_config()
        self.client = client or LLMClient(self.config)
        self.max_rounds = max_rounds
        self.max_result_chars = max_result_chars
        self.history_limit = history_limit
        self._turn_tools: list[dict[str, Any]] = []
        self.llm_tools = [_strip_confirm(t) for t in self.mcp.tools()]

    @staticmethod
    def _emit(cb: EventCallback | None, kind: str, payload: dict[str, Any]) -> None:
        if cb:
            cb(kind, payload)

    def send(self, session_id: str, user_text: str, on_event: EventCallback | None = None) -> dict[str, Any]:
        """处理一条用户消息，返回本轮最终回复或待确认卡片。"""
        if not self.store.get_session(session_id):
            raise KeyError("会话不存在")
        text = (user_text or "").strip()
        if not text:
            raise ValueError("消息不能为空")
        pending = self.store.pending_message(session_id)
        if pending:
            return {
                "reply": "上一条操作还在等你确认，请先点「确认执行」或「取消」，再继续对话。",
                "pending": pending["pending"],
                "events": [{"kind": "reply", "data": {"content": "请先处理待确认操作"}}],
            }
        self._turn_tools = []
        self.store.append_message(session_id, "user", text)
        messages = self._history_messages(session_id)
        return self._run(session_id, messages, on_event)

    def confirm(self, session_id: str, approved: bool, on_event: EventCallback | None = None) -> dict[str, Any]:
        """确认或取消一条待确认写操作。"""
        if not self.store.get_session(session_id):
            raise KeyError("会话不存在")
        pending_msg = self.store.pending_message(session_id)
        if not pending_msg:
            raise ValueError("当前没有待确认的操作")
        pending = pending_msg["pending"] or {}
        tool = pending.get("tool", "")
        args = pending.get("arguments") or {}
        self.store.set_status(session_id, pending_msg["id"], "confirmed" if approved else "cancelled")

        if not approved:
            reply = f"已取消「{tool}」操作，未对数据做任何修改。"
            self.store.append_message(session_id, "assistant", reply, status="cancelled")
            self._emit(on_event, "reply", {"content": reply})
            return {"reply": reply, "pending": None, "events": [{"kind": "reply", "data": {"content": reply}}]}

        self._turn_tools = []
        events: list[dict[str, Any]] = []
        self._emit(on_event, "tool_start", {"name": tool, "arguments": args, "confirmed": True})
        resp = self.mcp.call_tool(tool, {**args, "confirm": True})
        data, raw_text = _parse_result(resp)
        self.store.append_message(
            session_id, "tool", "", tool_name=tool, tool_args=args,
            tool_result=_clip(raw_text, self.max_result_chars), status="confirmed",
        )
        self._turn_tools.append({"tool_name": tool, "tool_result": raw_text})
        self._emit(on_event, "tool_end", {
            "name": tool, "confirmed": True, "is_error": bool(resp.get("isError")),
            "summary": _clip(raw_text, 400),
        })
        messages = self._history_messages(session_id)
        messages.append({
            "role": "user",
            "content": (
                f"用户已确认执行「{tool}」，工具返回：\n{_clip(raw_text, self.max_result_chars)}\n"
                "请用中文如实总结执行结果；若失败则说明原因，不要编造未返回的信息。"
            ),
        })
        return self._run(session_id, messages, on_event, events=events)

    def _run(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        on_event: EventCallback | None,
        events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        events = events if events is not None else []

        def emit(kind: str, payload: dict[str, Any]) -> None:
            events.append({"kind": kind, "data": payload})
            self._emit(on_event, kind, payload)

        try:
            for _ in range(self.max_rounds):
                stream = getattr(self.client, "chat_stream", None)
                if stream is not None:
                    # delta 只实时推送，不写入 events 列表，避免同步接口返回体膨胀
                    resp = stream(
                        messages, self.llm_tools,
                        on_delta=lambda piece: self._emit(on_event, "delta", {"text": piece}),
                    )
                else:
                    resp = self.client.chat(messages, self.llm_tools)
                calls = resp.get("tool_calls") or []
                if resp.get("content"):
                    messages.append({"role": "assistant", "content": resp["content"]})
                if not calls:
                    reply = resp.get("content") or "（模型未返回内容，请重试或换个问法）"
                    self.store.append_message(session_id, "assistant", reply)
                    cards = extract_cards_from_tools(self._turn_tools, reply)
                    emit("reply", {"content": reply})
                    return {"reply": reply, "pending": None, "cards": cards, "events": events}

                tool_notes: list[str] = []
                for call in calls:
                    name = call.get("name", "")
                    args = call.get("arguments") or {}
                    emit("tool_start", {"name": name, "arguments": args})
                    if name not in self.mcp_tool_names:
                        raw_text = f"未知工具：{name}"
                        data, resp_obj = {"message": raw_text}, {"isError": True, "content": [{"type": "text", "text": raw_text}]}
                    else:
                        resp_obj = self.mcp.call_tool(name, args)
                        data, raw_text = _parse_result(resp_obj)
                    emit("tool_end", {
                        "name": name, "is_error": bool(resp_obj.get("isError")),
                        "summary": _clip(raw_text, 400),
                    })

                    if isinstance(data, dict) and data.get("requires_confirmation"):
                        pending = {
                            "tool": name,
                            "arguments": args,
                            "action": data.get("action", name),
                            "preview": data.get("preview") or {},
                            "hint": data.get("hint", ""),
                        }
                        reply = f"需要你确认后才执行「{name}」，请核对下方操作摘要。"
                        self.store.append_message(
                            session_id, "tool", "", tool_name=name, tool_args=args,
                            tool_result=_clip(raw_text, self.max_result_chars),
                        )
                        msg = self.store.append_message(session_id, "assistant", reply, status="pending")
                        pending["message_id"] = msg["id"]
                        self.store.set_pending(session_id, msg["id"], pending)
                        emit("pending", pending)
                        return {"reply": reply, "pending": pending, "events": events}

                    self._turn_tools.append({"tool_name": name, "tool_result": raw_text})
                    self.store.append_message(
                        session_id, "tool", "", tool_name=name, tool_args=args,
                        tool_result=_clip(raw_text, self.max_result_chars),
                        status="error" if resp_obj.get("isError") else "ok",
                    )
                    note = f"工具 {name}({json.dumps(args, ensure_ascii=False)}) 返回：\n{_clip(raw_text, self.max_result_chars)}"
                    if resp_obj.get("isError"):
                        note += "\n（工具报错，请如实说明并调整，不要猜测结果。）"
                    tool_notes.append(note)
                messages.append({"role": "user", "content": "\n\n".join(tool_notes)})
            reply = f"已达到单轮工具调用上限（{self.max_rounds} 轮），请缩小问题范围后重试。"
            self.store.append_message(session_id, "assistant", reply)
            emit("reply", {"content": reply})
            return {"reply": reply, "pending": None, "events": events}
        except LLMError as exc:
            reply = f"模型调用失败：{exc}"
            self.store.append_message(session_id, "assistant", reply, status="error")
            emit("error", {"message": str(exc)})
            return {"reply": reply, "pending": None, "error": str(exc), "events": events}
        except Exception as exc:
            reply = f"处理失败：{exc}"
            self.store.append_message(session_id, "assistant", reply, status="error")
            emit("error", {"message": str(exc)})
            return {"reply": reply, "pending": None, "error": str(exc), "events": events}

    @property
    def mcp_tool_names(self) -> set[str]:
        return {t["name"] for t in self.llm_tools}

    def _history_messages(self, session_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for msg in self.store.messages(session_id, limit=self.history_limit):
            role = msg["role"]
            if role == "user":
                content = msg.get("content") or ""
            elif role == "assistant":
                content = msg.get("content") or ""
            elif role == "tool":
                content = f"[工具 {msg.get('tool_name') or ''} 返回]\n{msg.get('tool_result') or ''}"
            else:
                content = msg.get("content") or ""
            if not content.strip():
                continue
            content = _clip(content, self.max_result_chars)
            if out and out[-1]["role"] == "user" and role == "user":
                out[-1]["content"] += "\n\n" + content
            else:
                out.append({"role": "user" if role in ("user", "tool") else "assistant", "content": content})
        return out


def _strip_confirm(tool: dict[str, Any]) -> dict[str, Any]:
    """从 LLM 可见的工具 schema 中移除 confirm，确保 HITL 不可被模型绕过。"""
    t = copy.deepcopy(tool)
    schema = t.get("inputSchema") or {}
    (schema.get("properties") or {}).pop("confirm", None)
    required = schema.get("required")
    if isinstance(required, list) and "confirm" in required:
        required.remove("confirm")
    return t


def _parse_result(resp: dict[str, Any]) -> tuple[dict[str, Any], str]:
    content = resp.get("content") or []
    text = content[0].get("text", "") if content and isinstance(content[0], dict) else ""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        data = {"message": text}
    return (data if isinstance(data, dict) else {"message": text}), text


def _clip(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + f"\n…（已截断，共 {len(text)} 字）"
