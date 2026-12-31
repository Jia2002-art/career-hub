"""用户画像：清洗、匹配打分、收藏建议、存储与 MCP 工具的离线自测。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.models import Post  # noqa: E402
from career_hub.profile import (  # noqa: E402
    Profile,
    match_post,
    normalize_season,
    options_from_posts,
    profile_summary,
    suggest_from_favorites,
)
from career_hub.store import Store  # noqa: E402


def _post(**kw) -> Post:
    base = dict(
        fingerprint="fp-" + str(kw.get("title", "x")),
        title="普通帖子",
        content="正文内容",
        content_type="面经",
        job_tracks=[],
        tech_stack=[],
        companies=[],
        seasons=[],
    )
    base.update(kw)
    return Post(**base)


class ProfileNormalizeTests(unittest.TestCase):
    def test_clean_dedupe_and_split(self) -> None:
        p = Profile.from_dict({
            "target_roles": "后端开发，AI应用开发, 后端开发",
            "tech_stack": [" Agent ", "", "agent", "RAG"],
            "keywords": "  简历  ",
        })
        self.assertEqual(p.target_roles, ["后端开发", "AI应用开发"])
        self.assertEqual(p.tech_stack, ["Agent", "RAG"])  # 去空格 + 大小写去重
        self.assertEqual(p.keywords, ["简历"])
        self.assertFalse(p.is_empty)

    def test_empty_profile(self) -> None:
        self.assertTrue(Profile.from_dict(None).is_empty)
        self.assertTrue(Profile.from_dict({"target_roles": [], "tech_stack": "  "}).is_empty)

    def test_season_normalize(self) -> None:
        self.assertEqual(normalize_season("暑期实习"), "实习")
        self.assertEqual(normalize_season("日常实习"), "实习")
        self.assertEqual(normalize_season("春招"), "春招")
        self.assertEqual(normalize_season("校招"), "秋招")
        self.assertEqual(normalize_season("提前批"), "秋招")
        p = Profile.from_dict({"seasons": ["暑期实习", "实习", "秋招", "春招"]})
        self.assertEqual(p.seasons, ["实习", "秋招", "春招"])

    def test_field_cap(self) -> None:
        p = Profile.from_dict({"tech_stack": [f"t{i}" for i in range(40)]})
        self.assertEqual(len(p.tech_stack), 20)


class MatchPostTests(unittest.TestCase):
    def test_empty_profile_never_matches(self) -> None:
        m = match_post(_post(job_tracks=["后端开发"]), Profile())
        self.assertFalse(m["matched"])
        self.assertEqual(m["score"], 0)
        self.assertEqual(m["hits"], [])

    def test_job_track_hit(self) -> None:
        prof = Profile(target_roles=["后端开发"])
        m = match_post(_post(job_tracks=["后端开发", "前端开发"]), prof)
        self.assertTrue(m["matched"])
        self.assertEqual(m["score"], 4)
        self.assertEqual(m["percent"], 33)
        self.assertEqual(m["level"], "中")
        self.assertEqual([h["kind"] for h in m["hits"]], ["job_track"])
        self.assertEqual(m["hits"][0]["kind_label"], "目标岗位")

    def test_tech_hits_are_capped(self) -> None:
        prof = Profile(tech_stack=["Python", "Redis", "Agent", "RAG", "MCP"])
        post = _post(tech_stack=["Python", "Redis", "Agent", "RAG", "MCP"])
        m = match_post(post, prof)
        self.assertEqual(len([h for h in m["hits"] if h["kind"] == "tech"]), 3)  # 封顶 3 个
        self.assertEqual(m["score"], 6)
        self.assertEqual(m["percent"], 50)

    def test_no_false_positive(self) -> None:
        prof = Profile(target_roles=["后端开发"], tech_stack=["Java"], companies=["字节跳动"])
        m = match_post(_post(job_tracks=["前端开发"], tech_stack=["Vue"], companies=["腾讯"]), prof)
        self.assertFalse(m["matched"])
        self.assertEqual(m["percent"], 0)
        self.assertEqual(m["level"], "")

    def test_all_kinds_and_percent_saturates(self) -> None:
        prof = Profile(
            target_roles=["后端开发", "AI应用开发"],
            tech_stack=["Python", "Redis", "Agent"],
            companies=["字节跳动"],
            seasons=["秋招"],
            content_types=["面经"],
            keywords=["大模型", "agent"],
        )
        post = _post(
            title="字节后端秋招面经：大模型 Agent 岗",
            content="问了 Redis 和 Python 基础",
            content_type="面经",
            job_tracks=["后端开发", "AI应用开发"],
            tech_stack=["Python", "Redis", "Agent"],
            companies=["字节跳动"],
            seasons=["秋招"],
        )
        m = match_post(post, prof)
        kinds = {h["kind"] for h in m["hits"]}
        self.assertEqual(kinds, {"job_track", "tech", "company", "season", "content_type", "keyword"})
        # 基础分 21 + 标题直击加权，封顶 100%
        self.assertGreaterEqual(m["score"], 21)
        self.assertEqual(m["percent"], 100)
        self.assertEqual(m["level"], "强")
        labels = [h["label"] for h in m["hits"]]
        self.assertIn("大模型", labels)
        # 关键词大小写不敏感：画像里的 agent 命中正文里的 Agent
        self.assertTrue(any(h["kind"] == "keyword" and h["label"] == "agent" for h in m["hits"]))

    def test_synonym_and_title_bonus(self) -> None:
        prof = Profile(target_roles=["AI应用开发"], tech_stack=["Spring Boot"], companies=["字节跳动"])
        post = _post(
            title="字节 Agent 岗位一面复盘",
            content="聊了 SpringBoot 和 RAG 项目",
            job_tracks=["大模型"],
            tech_stack=["SpringBoot"],
            companies=["字节"],
        )
        m = match_post(post, prof)
        self.assertTrue(m["matched"])
        self.assertEqual(m["level"], "强")
        self.assertEqual({h["kind"] for h in m["hits"]}, {"job_track", "tech", "company"})

    def test_season_uses_group(self) -> None:
        prof = Profile(seasons=["实习"])
        m = match_post(_post(seasons=["暑期实习", "转正"]), prof)
        self.assertTrue(m["matched"])
        self.assertEqual(m["hits"][0]["label"], "实习")


class SuggestionAndOptionsTests(unittest.TestCase):
    def test_options_from_posts(self) -> None:
        posts = [
            _post(title="a", job_tracks=["后端开发", "未分类"], tech_stack=["Java"], companies=["字节跳动"]),
            _post(title="b", job_tracks=["后端开发"], tech_stack=["Java", "Redis"], companies=["字节跳动", "腾讯"]),
        ]
        opts = options_from_posts(posts)
        self.assertNotIn("未分类", [o["value"] for o in opts["target_roles"]])
        self.assertEqual(opts["target_roles"][0], {"value": "后端开发", "count": 2})
        self.assertEqual(opts["tech_stack"][0], {"value": "Java", "count": 2})
        self.assertEqual([o["value"] for o in opts["seasons"]], ["春招", "秋招", "实习"])

    def test_suggest_from_favorites_excludes_existing(self) -> None:
        fav1 = _post(title="f1", tech_stack=["Agent", "RAG"], job_tracks=["AI应用开发"], seasons=["秋招"], content_type="面经")
        fav2 = _post(title="f2", tech_stack=["Agent"], job_tracks=["AI应用开发"], seasons=["暑期实习"], content_type="简历")
        other = _post(title="o1", tech_stack=["Agent"], job_tracks=["AI应用开发"])
        posts = [fav1, fav2, other]
        prof = Profile(target_roles=["AI应用开发"])
        s = suggest_from_favorites(posts, [fav1.fingerprint, fav2.fingerprint], prof)
        self.assertEqual(s["favorites_count"], 2)
        # 收藏里已含岗位但画像已有 → 不再建议
        self.assertEqual(s["target_roles"], [])
        # 技术栈：Agent 出现 2 次排前；只统计收藏的帖子（other 不计）
        self.assertEqual(s["tech_stack"], [{"value": "Agent", "count": 2}, {"value": "RAG", "count": 1}])
        seasons = {x["value"]: x["count"] for x in s["seasons"]}
        self.assertEqual(seasons, {"秋招": 1, "实习": 1})  # 暑期实习归一到 实习
        self.assertEqual(
            {x["value"]: x["count"] for x in s["content_types"]}, {"面经": 1, "简历": 1}
        )

    def test_suggest_empty_when_no_favorites(self) -> None:
        s = suggest_from_favorites([_post()], [], Profile())
        self.assertEqual(s["favorites_count"], 0)
        self.assertEqual(s["tech_stack"], [])

    def test_profile_summary(self) -> None:
        self.assertEqual(profile_summary(Profile()), "（空）")
        text = profile_summary(Profile(target_roles=["后端开发"], tech_stack=["Agent", "RAG"]))
        self.assertIn("目标岗位：后端开发", text)
        self.assertIn("技术栈：Agent / RAG", text)


class StoreProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "posts.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_profile_roundtrip_and_survives_clear(self) -> None:
        self.assertEqual(self.store.load_profile(), {})
        data = Profile(target_roles=["后端开发"], tech_stack=["Agent"]).to_dict()
        self.store.save_profile(data)
        loaded = Profile.from_dict(self.store.load_profile())
        self.assertEqual(loaded.target_roles, ["后端开发"])
        self.assertEqual(loaded.tech_stack, ["Agent"])
        # 清空帖子库不应清掉用户画像
        self.store.clear_all()
        self.assertEqual(Profile.from_dict(self.store.load_profile()).target_roles, ["后端开发"])

    def test_save_overwrites_single_row(self) -> None:
        self.store.save_profile({"target_roles": ["A"]})
        self.store.save_profile({"target_roles": ["B"]})
        self.assertEqual(self.store.load_profile()["target_roles"], ["B"])

    def test_corrupt_profile_json_falls_back_empty(self) -> None:
        with self.store._connection() as conn:
            conn.execute("INSERT OR REPLACE INTO profile (id, data, updated_at) VALUES (1, 'not-json', '')")
        self.assertEqual(self.store.load_profile(), {})


class MCPProfileToolTests(unittest.TestCase):
    def setUp(self) -> None:
        from career_hub.mcp_server import MCPServer
        from career_hub.resume_store import ResumeStore

        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.store = Store(base / "posts.db")
        self.store.save_posts(
            [_post(fingerprint="fp1", title="后端秋招面经", job_tracks=["后端开发"], tech_stack=["Agent"])],
            {},
            record_import=False,
        )
        self.server = MCPServer(
            store=self.store,
            resumes=ResumeStore(base / "resumes.db"),
            export_dir=base / "exports",
            raw_dir=base / "raw",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _call(self, name: str, args: dict | None = None) -> dict:
        import json

        resp = self.server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        })
        assert resp is not None
        content = resp["result"]["content"][0]["text"]
        return json.loads(content)

    def test_get_profile_initially_empty(self) -> None:
        r = self._call("get_profile")
        self.assertTrue(r["is_empty"])
        self.assertEqual(r["total_posts"], 1)
        self.assertEqual(r["matched_posts"], 0)

    def test_update_profile_requires_confirmation(self) -> None:
        pending = self._call("update_profile", {"target_roles": ["后端开发"], "tech_stack": ["Agent"]})
        self.assertTrue(pending.get("requires_confirmation"))
        self.assertTrue(self._call("get_profile")["is_empty"])  # 未确认不落库
        done = self._call("update_profile", {
            "target_roles": ["后端开发"], "tech_stack": ["Agent"], "confirm": True,
        })
        self.assertEqual(done["profile"]["target_roles"], ["后端开发"])
        self.assertEqual(done["matched_posts"], 1)
        after = self._call("get_profile")
        self.assertFalse(after["is_empty"])
        self.assertEqual(after["top_matches"][0]["fingerprint"], "fp1")
        self.assertIn("后端开发", after["top_matches"][0]["hits"])

    def test_update_profile_merges_only_passed_fields(self) -> None:
        self._call("update_profile", {
            "target_roles": ["后端开发"], "tech_stack": ["Agent"], "confirm": True,
        })
        # 只传 companies：其余字段保持
        r = self._call("update_profile", {"companies": ["字节跳动"], "confirm": True})
        self.assertEqual(r["profile"]["target_roles"], ["后端开发"])
        self.assertEqual(r["profile"]["tech_stack"], ["Agent"])
        self.assertEqual(r["profile"]["companies"], ["字节跳动"])
        # 传空数组：清空该字段
        r = self._call("update_profile", {"target_roles": [], "confirm": True})
        self.assertEqual(r["profile"]["target_roles"], [])
        self.assertEqual(r["profile"]["tech_stack"], ["Agent"])


if __name__ == "__main__":
    unittest.main()
