"""对话 Agent 离线自测：模型配置、工具循环、HITL 确认、会话 API。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.agent import ChatAgent, _strip_confirm  # noqa: E402
from career_hub.chat_store import ChatStore  # noqa: E402
from career_hub.llm_client import LLMClient, LLMError  # noqa: E402
from career_hub.llm_config import load_config, save_config  # noqa: E402
from career_hub.mcp_server import MCPServer  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.store import Store  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class FakeClient:
    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        self.calls.append({"messages": messages, "tools": tools})
        return self.responses.pop(0)


class FakeStreamClient:
    def __init__(self, pieces: list[str], result: dict) -> None:
        self.pieces = pieces
        self.result = result

    def chat_stream(self, messages: list[dict], tools: list[dict] | None = None,
                    on_delta=None) -> dict:
        for piece in self.pieces:
            if on_delta:
                on_delta(piece)
        return self.result


def _call(name: str, args: dict | None = None, cid: str = "c1") -> dict:
    return {"content": "", "tool_calls": [{"id": cid, "name": name, "arguments": args or {}}], "finish_reason": "tool_calls"}


def _text(content: str) -> dict:
    return {"content": content, "tool_calls": [], "finish_reason": "stop"}


class LLMConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "llm_config.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_defaults_and_env_override(self) -> None:
        cfg = load_config(self.path)
        self.assertEqual(cfg.provider, "deepseek")
        self.assertEqual(cfg.model, "deepseek-chat")
        self.assertFalse(cfg.is_ready)
        with patch.dict("os.environ", {"CAREER_HUB_LLM_API_KEY": "sk-env-key"}):
            cfg = load_config(self.path)
            self.assertEqual(cfg.api_key, "sk-env-key")
            self.assertTrue(cfg.is_ready)
            self.assertEqual(cfg.public_dict()["source"], "env")

    def test_save_masks_key_and_preserves_on_omit(self) -> None:
        cfg = save_config({"provider": "qwen", "api_key": "sk-1234567890abcdef"}, self.path)
        self.assertEqual(cfg.provider, "qwen")
        self.assertEqual(cfg.model, "qwen-plus")
        self.assertEqual(cfg.base_url, "https://dashscope.aliyuncs.com/compatible-mode/v1")
        pub = cfg.public_dict()
        self.assertTrue(pub["has_api_key"])
        self.assertNotIn("sk-1234567890abcdef", pub["api_key_mask"])
        self.assertNotIn("sk-1234567890abcdef", json.dumps(pub))

        cfg2 = save_config({"model": "qwen-turbo"}, self.path)
        self.assertEqual(cfg2.api_key, "sk-1234567890abcdef")
        self.assertEqual(cfg2.model, "qwen-turbo")
        cfg3 = save_config({}, self.path)
        self.assertEqual(cfg3.api_key, "sk-1234567890abcdef")

    def test_custom_provider(self) -> None:
        cfg = save_config({"provider": "custom", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5"}, self.path)
        self.assertEqual(cfg.base_url, "http://127.0.0.1:11434/v1")
        self.assertEqual(cfg.model, "qwen2.5")


class LLMClientTests(unittest.TestCase):
    def test_builds_request_and_parses_tool_calls(self) -> None:
        from career_hub.llm_config import LLMConfig
        cfg = LLMConfig(api_key="sk-test")
        payload = {
            "choices": [{"message": {
                "content": "",
                "tool_calls": [{"id": "c1", "function": {"name": "get_stats", "arguments": "{}"}}],
            }, "finish_reason": "tool_calls"}],
        }
        class Resp:
            def read(self): return json.dumps(payload).encode("utf-8")
            def __enter__(self): return self
            def __exit__(self, *a): return False
        with patch("career_hub.llm_client.urllib.request.urlopen", return_value=Resp()) as mocked:
            out = LLMClient(cfg).chat([{"role": "user", "content": "hi"}], [
                {"name": "get_stats", "description": "统计", "inputSchema": {"type": "object", "properties": {}}},
            ])
        self.assertEqual(out["tool_calls"][0]["name"], "get_stats")
        req = mocked.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), "Bearer sk-test")
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["tools"], [{
            "type": "function",
            "function": {"name": "get_stats", "description": "统计",
                         "parameters": {"type": "object", "properties": {}}},
        }])

    def test_openai_tools_passthrough(self) -> None:
        from career_hub.llm_client import _to_openai_tools
        already = {"type": "function", "function": {"name": "f", "parameters": {}}}
        self.assertEqual(_to_openai_tools([already]), [already])

    def test_stream_parses_delta_and_tool_calls(self) -> None:
        from career_hub.llm_config import LLMConfig
        chunks = [
            {"choices": [{"delta": {"content": "帮"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": "你查"}, "finish_reason": None}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1",
                "function": {"name": "search_posts", "arguments": '{"q":'}}]}, "finish_reason": None}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0,
                "function": {"arguments": '"后端"}'}}]}, "finish_reason": "tool_calls"}]},
        ]
        lines = [f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode("utf-8") for c in chunks]
        lines.append(b"data: [DONE]\n\n")

        class Resp:
            def __iter__(self): return iter(lines)
            def __enter__(self): return self
            def __exit__(self, *a): return False

        deltas: list[str] = []
        with patch("career_hub.llm_client.urllib.request.urlopen", return_value=Resp()):
            out = LLMClient(LLMConfig(api_key="sk-test")).chat_stream(
                [{"role": "user", "content": "hi"}], None, on_delta=deltas.append,
            )
        self.assertEqual("".join(deltas), "帮你查")
        self.assertEqual(out["content"], "帮你查")
        self.assertEqual(out["finish_reason"], "tool_calls")
        self.assertEqual(out["tool_calls"], [{
            "id": "c1", "name": "search_posts", "arguments": {"q": "后端"},
            "raw_arguments": '{"q":"后端"}',
        }])

    def test_missing_key_raises(self) -> None:
        from career_hub.llm_config import LLMConfig
        with self.assertRaises(LLMError):
            LLMClient(LLMConfig()).chat([])


class ChatAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.store = Store(base / "posts.db")
        self.resumes = ResumeStore(base / "resumes.db")
        self.mcp = MCPServer(store=self.store, resumes=self.resumes,
                             export_dir=base / "exports", raw_dir=base / "raw")
        self.chat = ChatStore(base / "chat.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_confirm_not_exposed_to_model(self) -> None:
        agent = ChatAgent(self.mcp, self.chat, client=FakeClient([]))
        names = {t["name"] for t in agent.llm_tools}
        self.assertEqual(len(names), 28)
        for tool in agent.llm_tools:
            self.assertNotIn("confirm", tool["inputSchema"]["properties"])
        from career_hub.llm_client import _to_openai_tools
        for tool in _to_openai_tools(agent.llm_tools):
            self.assertEqual(tool["type"], "function")
            self.assertNotIn("confirm", tool["function"]["parameters"]["properties"])
        self.assertEqual(_strip_confirm({"inputSchema": {"required": ["confirm", "content"], "properties": {"confirm": {}}}})["inputSchema"]["required"], ["content"])

    def test_readonly_tool_loop(self) -> None:
        fake = FakeClient([_call("get_stats"), _text("库内共有 0 篇帖子。")])
        agent = ChatAgent(self.mcp, self.chat, client=fake)
        sid = self.chat.create_session()["id"]
        out = agent.send(sid, "现在库里有多少帖子？")
        self.assertEqual(out["reply"], "库内共有 0 篇帖子。")
        self.assertIsNone(out["pending"])
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(any("工具 get_stats(" in m["content"] for m in fake.calls[1]["messages"]))
        msgs = self.chat.messages(sid)
        self.assertEqual([m["role"] for m in msgs], ["user", "tool", "assistant"])
        self.assertIn("帖子", self.chat.list_sessions()[0]["title"])

    def test_write_tool_requires_hitl_and_confirm(self) -> None:
        content = "项目经历\n- 用 Redis + Lua 实现订单幂等，压测 1000 次零超扣\n"
        fake = FakeClient([
            _call("create_resume", {"title": "简历", "content": content}, "c1"),
            _text("已按你的确认创建简历。"),
        ])
        agent = ChatAgent(self.mcp, self.chat, client=fake)
        sid = self.chat.create_session()["id"]
        out = agent.send(sid, "帮我建一份简历")
        self.assertTrue(out["pending"])
        self.assertEqual(out["pending"]["tool"], "create_resume")
        self.assertEqual(self.resumes.list_resumes(), [])
        # 有 pending 时拒绝新消息
        blocked = agent.send(sid, "再问一句")
        self.assertIn("等你确认", blocked["reply"])
        self.assertEqual(len(fake.calls), 1)

        # 取消不写库
        cancelled = agent.confirm(sid, False)
        self.assertIn("已取消", cancelled["reply"])
        self.assertEqual(self.resumes.list_resumes(), [])

    def test_confirm_executes_write(self) -> None:
        content = "项目经历\n- 用 Redis + Lua 实现订单幂等，压测 1000 次零超扣\n"
        fake = FakeClient([
            _call("create_resume", {"title": "简历", "content": content}, "c1"),
            _text("已确认创建，当前 1 份简历。"),
        ])
        agent = ChatAgent(self.mcp, self.chat, client=fake)
        sid = self.chat.create_session()["id"]
        agent.send(sid, "帮我建一份简历")
        out = agent.confirm(sid, True)
        self.assertEqual(len(self.resumes.list_resumes()), 1)
        self.assertIn("已确认创建", out["reply"])
        self.assertIsNone(out["pending"])

    def test_stream_emits_delta_events(self) -> None:
        fake = FakeStreamClient(["库内", "共 0 篇"], _text("库内共 0 篇。"))
        agent = ChatAgent(self.mcp, self.chat, client=fake)
        sid = self.chat.create_session()["id"]
        seen: list[tuple[str, dict]] = []
        out = agent.send(sid, "几篇？", on_event=lambda k, d: seen.append((k, d)))
        self.assertEqual([d["text"] for k, d in seen if k == "delta"], ["库内", "共 0 篇"])
        self.assertTrue(any(k == "reply" for k, _ in seen))
        self.assertFalse(any(e["kind"] == "delta" for e in out["events"]))

    def test_max_rounds_guard(self) -> None:
        fake = FakeClient([_call("get_stats", cid=f"c{i}") for i in range(5)])
        agent = ChatAgent(self.mcp, self.chat, client=fake, max_rounds=2)
        sid = self.chat.create_session()["id"]
        out = agent.send(sid, "一直查")
        self.assertIn("上限", out["reply"])
        self.assertEqual(len(fake.calls), 2)


class ChatApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.cfg_path = base / "llm_config.json"
        self.app = create_app(
            db_path=base / "posts.db", resume_db_path=base / "resumes.db",
            export_dir=base / "exports", raw_dir=base / "raw",
            chat_db_path=base / "chat.db", llm_config_path=self.cfg_path,
        )
        from fastapi.testclient import TestClient
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_config_and_sessions_api(self) -> None:
        cfg = self.client.get("/api/chat/config").json()
        self.assertEqual(cfg["provider"], "deepseek")
        self.assertFalse(cfg["ready"])
        saved = self.client.put("/api/chat/config", json={"provider": "deepseek", "api_key": "sk-abc12345xyz"}).json()
        self.assertTrue(saved["ready"])
        self.assertNotIn("sk-abc12345xyz", json.dumps(saved))
        self.assertEqual(len(self.client.get("/api/chat/tools").json()["tools"]), 28)

        s = self.client.post("/api/chat/sessions").json()
        self.assertIn(s["id"], [x["id"] for x in self.client.get("/api/chat/sessions").json()["items"]])
        self.assertEqual(self.client.get(f"/api/chat/sessions/{s['id']}").json()["messages"], [])
        self.assertTrue(self.client.delete(f"/api/chat/sessions/{s['id']}").json()["deleted"])

    def test_send_and_confirm_api(self) -> None:
        self.client.put("/api/chat/config", json={"api_key": "sk-abc12345xyz"})
        fake = FakeClient([_text("已核对：库内 0 篇帖子。")])
        with patch("career_hub.web_api.ChatAgent", side_effect=lambda *a, **kw: ChatAgent(*a, client=fake, **kw)):
            s = self.client.post("/api/chat/sessions").json()
            res = self.client.post(f"/api/chat/sessions/{s['id']}/send", json={"message": "库里几篇？"})
            self.assertEqual(res.status_code, 200)
            self.assertIn("0 篇", res.json()["reply"])
            self.assertIn("<", res.json()["content_html"])
            self.assertEqual(len(self.client.get(f"/api/chat/sessions/{s['id']}").json()["messages"]), 2)

    def test_stream_api_emits_sse(self) -> None:
        self.client.put("/api/chat/config", json={"api_key": "sk-abc12345xyz"})
        fake = FakeStreamClient(["已核", "对完毕"], _text("已核对完毕：0 篇。"))
        with patch("career_hub.web_api.ChatAgent", side_effect=lambda *a, **kw: ChatAgent(*a, client=fake, **kw)):
            s = self.client.post("/api/chat/sessions").json()
            res = self.client.post(f"/api/chat/sessions/{s['id']}/stream", json={"message": "几篇？"})
            self.assertEqual(res.status_code, 200)
            self.assertIn("text/event-stream", res.headers["content-type"])
            text = res.text
            self.assertIn("event: delta\ndata: ", text)
            self.assertIn("event: reply\ndata: ", text)
            self.assertIn("event: done\ndata: ", text)
            self.assertIn("已核对完毕", text)

    def test_confirm_without_pending_returns_400(self) -> None:
        s = self.client.post("/api/chat/sessions").json()
        res = self.client.post(f"/api/chat/sessions/{s['id']}/confirm", json={"approved": True})
        self.assertEqual(res.status_code, 400)

    def test_rename_session_api(self) -> None:
        s = self.client.post("/api/chat/sessions").json()
        res = self.client.patch(f"/api/chat/sessions/{s['id']}", json={"title": "秋招后端复盘"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["title"], "秋招后端复盘")
        self.assertEqual(self.client.patch(f"/api/chat/sessions/{s['id']}", json={"title": "   "}).status_code, 400)
        self.assertEqual(self.client.patch("/api/chat/sessions/not-exist", json={"title": "x"}).status_code, 404)

    def test_extract_cards_from_tools_merges_and_prioritizes(self) -> None:
        from career_hub.agent import extract_cards_from_tools
        tool_msgs = [
            {
                "tool_name": "search_posts",
                "tool_result": json.dumps({
                    "items": [
                        {
                            "fingerprint": "id:nc:1", "title": "字节一面凉经", "content_type": "面经",
                            "companies": ["字节跳动"], "tech_stack": ["Java", "Redis"], "url": "https://nowcoder.com/1",
                        },
                        {
                            "fingerprint": "id:nc:2", "title": "字节AI Agent二面", "content_type": "面经",
                            "companies": ["字节跳动"], "tech_stack": ["LangGraph"], "url": "https://nowcoder.com/2",
                        },
                    ],
                }, ensure_ascii=False),
            },
            {
                "tool_name": "get_profile",
                "tool_result": json.dumps({
                    "top_matches": [
                        {"fingerprint": "id:nc:2", "title": "字节AI Agent二面", "content_type": "面经", "percent": 100},
                    ],
                }, ensure_ascii=False),
            },
        ]
        cards = extract_cards_from_tools(tool_msgs, "推荐先看 字节AI Agent二面 (id:nc:2)，再看 id:nc:1")
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["fingerprint"], "id:nc:2")
        self.assertEqual(cards[0]["percent"], 100)
        self.assertEqual(cards[0]["url"], "https://nowcoder.com/2")
        self.assertEqual(cards[1]["fingerprint"], "id:nc:1")


if __name__ == "__main__":
    unittest.main()
