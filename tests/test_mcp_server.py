"""MCP 工具层离线自测：协议握手、工具清单、只读查询、写操作两步确认、stdio 子进程。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.jobs import JobStore  # noqa: E402
from career_hub.mcp_server import MCPServer  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.store import Store  # noqa: E402


class MCPServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.server = MCPServer(
            store=Store(base / "posts.db"),
            resumes=ResumeStore(base / "resumes.db"),
            jobs=JobStore(base / "jobs.db"),
            autofill_profile_path=base / "autofill_profile.json",
            export_dir=base / "exports",
            raw_dir=base / "raw",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _result(self, name: str, args: dict | None = None) -> dict:
        resp = self.server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        })
        assert resp is not None
        content = resp["result"]["content"][0]["text"]
        return json.loads(content)

    def test_handshake_and_tools_list(self) -> None:
        init = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "career-hub")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        listed = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in listed["result"]["tools"]]
        self.assertIn("search_posts", names)
        self.assertIn("diagnose_resume", names)
        self.assertIn("nowcoder_collect", names)
        self.assertIn("build_resume", names)
        self.assertIn("list_resume_styles", names)
        self.assertIn("get_profile", names)
        self.assertIn("update_profile", names)
        self.assertIn("list_applications", names)
        self.assertIn("application_stats", names)
        self.assertIn("add_application", names)
        self.assertIn("advance_application", names)
        self.assertEqual(len(names), 28)
        self.assertIn("get_resume", names)
        self.assertIn("export_resume_pdf", names)
        self.assertIn("list_job_recommendations", names)
        self.assertIn("get_autofill_profile", names)
        self.assertIn("update_autofill_profile", names)
        for tool in listed["result"]["tools"]:
            if tool["name"] in ("nowcoder_collect", "create_resume", "rollback_resume"):
                self.assertIn("confirm", tool["inputSchema"]["properties"])

    def test_readonly_tools(self) -> None:
        stats = self._result("get_stats")
        self.assertEqual(stats["posts"], 0)
        self.assertIn("content_type", stats)
        self.assertEqual(self._result("search_posts", {"q": "Redis"})["total"], 0)
        self.assertEqual(self._result("list_snippets")["total"], 0)
        self.assertEqual(self._result("list_resumes")["items"], [])
        diag = self._result("diagnose_resume", {"content": "项目经历\n- 使用 Redis 做缓存\n"})
        self.assertIn("score", diag)
        err = self.server.call_tool("diagnose_resume", {})
        self.assertTrue(err["isError"])

    def test_write_tools_require_confirmation(self) -> None:
        content = "项目经历\n- 用 Redis + Lua 实现订单幂等，压测 1000 次零超扣\n"
        first = self._result("create_resume", {"title": "求职简历", "content": content, "target_role": "后端"})
        self.assertTrue(first["requires_confirmation"])
        self.assertEqual(first["preview"]["chars"], len(content))
        self.assertEqual(self._result("list_resumes")["items"], [])

        created = self._result("create_resume", {
            "title": "求职简历", "content": content, "target_role": "后端", "confirm": True,
        })
        rid = created["id"]
        self.assertEqual(created["current_version"], 1)

        v2_content = content + "- 引入两级缓存，P95 从 225ms 降至 144ms\n"
        self.assertTrue(self._result("save_resume_version", {
            "resume_id": rid, "content": v2_content, "note": "补充指标",
        })["requires_confirmation"])
        self.assertEqual(self.server.resumes.get_resume(rid)["current_version"], 1)

        saved = self._result("save_resume_version", {
            "resume_id": rid, "content": v2_content, "note": "补充指标", "confirm": True,
        })
        self.assertEqual(saved["current_version"], 2)

        self.assertTrue(self._result("rollback_resume", {
            "resume_id": rid, "version": 1,
        })["requires_confirmation"])
        rolled = self._result("rollback_resume", {
            "resume_id": rid, "version": 1, "confirm": True,
        })
        self.assertEqual(rolled["current_version"], 3)
        self.assertEqual(len(self.server.resumes.get_resume(rid)["versions"]), 3)
        diff = self._result("compare_versions", {"resume_id": rid, "v1": 1, "v2": 2})
        self.assertTrue(any(line["type"] == "add" for line in diff["lines"]))

    def test_collect_preview_clamps_limits(self) -> None:
        preview = self._result("nowcoder_collect", {
            "query": "字节 后端 面经", "max_details": 999, "max_requests": 999, "delay": 0.1,
        })
        self.assertTrue(preview["requires_confirmation"])
        self.assertEqual(preview["preview"]["max_details"], 10)
        self.assertEqual(preview["preview"]["max_requests"], 16)
        self.assertEqual(preview["preview"]["delay_seconds"], 2.0)

    def test_jobs_and_autofill_tools(self) -> None:
        # 职位推荐与信息源只读查询
        sources = self._result("list_job_sources")
        self.assertIn("sources", sources)
        self.assertIn("blocked_companies", sources)

        recs = self._result("list_job_recommendations", {"limit": 5})
        self.assertIn("items", recs)
        self.assertEqual(recs["total"], 0)

        # 拉取信息源需要两步确认
        fetch_preview = self._result("fetch_job_sources")
        self.assertTrue(fetch_preview["requires_confirmation"])
        self.assertEqual(fetch_preview["action"], "fetch_job_sources")

        # 屏蔽/取消屏蔽公司（两步确认）
        block_preview = self._result("block_company", {"company": "某某外包公司"})
        self.assertTrue(block_preview["requires_confirmation"])
        self.assertEqual(self.server.jobs.list_blocked(), [])

        blocked = self._result("block_company", {"company": "某某外包公司", "confirm": True})
        self.assertEqual(blocked["company"], "某某外包公司")
        self.assertEqual(len(self.server.jobs.list_blocked()), 1)

        unblocked = self._result("block_company", {"company": "某某外包公司", "unblock": True, "confirm": True})
        self.assertTrue(unblocked["unblocked"])
        self.assertEqual(self.server.jobs.list_blocked(), [])

        # 网申结构化资料读取与更新（两步确认）
        prof0 = self._result("get_autofill_profile")
        self.assertFalse(prof0["ready"])

        upd_preview = self._result("update_autofill_profile", {
            "name": "张三",
            "phone": "13800138000",
            "email": "zhangsan@example.com",
            "education": [{"school": "浙江大学", "major": "计算机科学与技术", "degree": "硕士"}],
        })
        self.assertTrue(upd_preview["requires_confirmation"])
        self.assertEqual(upd_preview["action"], "update_autofill_profile")
        self.assertFalse(self._result("get_autofill_profile")["ready"])

        updated = self._result("update_autofill_profile", {
            "name": "张三",
            "phone": "13800138000",
            "email": "zhangsan@example.com",
            "education": [{"school": "浙江大学", "major": "计算机科学与技术", "degree": "硕士"}],
            "confirm": True,
        })
        self.assertTrue(updated["ready"])
        self.assertEqual(updated["profile"]["name"], "张三")
        self.assertEqual(updated["profile"]["education"][0]["school"], "浙江大学")

        # 增量合并更新，不丢失已有字段
        merged = self._result("update_autofill_profile", {
            "github": "https://github.com/zhangsan",
            "confirm": True,
        })
        self.assertEqual(merged["profile"]["name"], "张三")
        self.assertEqual(merged["profile"]["github"], "https://github.com/zhangsan")

    def test_stdio_transport(self) -> None:
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "search_posts", "arguments": {"limit": 2}}},
        ]
        payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "mcp"],
            input=payload, text=True, encoding="utf-8", capture_output=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        responses = [json.loads(ln) for ln in lines]
        self.assertEqual(responses[0]["id"], 1)
        self.assertEqual(len(responses[1]["result"]["tools"]), 28)
        self.assertFalse(responses[2]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
