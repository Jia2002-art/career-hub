"""零依赖自测：python -m unittest discover -s tests -v"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.classifier import classify_post, classify_title_and_content  # noqa: E402
from career_hub.exporter import export_all  # noqa: E402
from career_hub.extractor import extract_snippets  # noqa: E402
from career_hub.importers import dedupe, import_path  # noqa: E402
from career_hub.models import Post  # noqa: E402
from career_hub.nowcoder import (  # noqa: E402
    PlatformRateLimit,
    NowcoderCollector,
    html_to_text,
)
from career_hub.pipeline import run_import, run_nowcoder, run_reclassify  # noqa: E402
from career_hub.store import Store  # noqa: E402


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_json_import_and_dedupe(self) -> None:
        p = self.base / "posts.json"
        p.write_text(json.dumps([
            {"note_id": "a1", "title": "面经", "desc": "Redis 缓存穿透", "liked_count": "1.2万"},
            {"note_id": "a1", "title": "面经简版", "desc": "Redis"},
            {"note_id": "a2", "title": "简历模板", "content": "Vue3 项目描述"},
        ], ensure_ascii=False), encoding="utf-8")
        posts = import_path(p)
        self.assertEqual(len(posts), 3)
        unique, removed = dedupe(posts)
        self.assertEqual(removed, 1)
        self.assertEqual(len(unique), 2)
        self.assertEqual(unique[0].liked_count, 12000)
        self.assertEqual(unique[0].content, "Redis 缓存穿透")

    def test_csv_md_txt_html_import(self) -> None:
        csv_p = self.base / "a.csv"
        csv_p.write_text("title,content,url\n后端面经,MySQL 索引,https://example.com/1\n", encoding="utf-8")
        md_p = self.base / "b.md"
        md_p.write_text("# 汇总\n\n## AI 面经\nAgent RAG\n\n---\n\n## 项目经历\nFastAPI SSE\n", encoding="utf-8")
        txt_p = self.base / "c.txt"
        txt_p.write_text("秋招时间线\n投递 80 份，约面 19 家\n=====\n实习日记\n负责接口开发\n", encoding="utf-8")
        html_p = self.base / "d.html"
        html_p.write_text("<html><body><h2>字节面经</h2><p>Redis 缓存击穿</p><p>手撕 LRU</p></body></html>", encoding="utf-8")
        self.assertEqual(len(import_path(csv_p)), 1)
        self.assertEqual(len(import_path(md_p)), 2)
        self.assertEqual(len(import_path(txt_p)), 2)
        self.assertEqual(len(import_path(html_p)), 1)

    def test_classification_and_ocr_flag(self) -> None:
        post = classify_post(Post(
            title="2026 届小红书 AI 应用开发实习面经",
            content="具体题目整理成图了，见图 p1 p2",
            image_count=4,
        ))
        self.assertEqual(post.content_type, "面经")
        self.assertIn("AI应用开发", post.job_tracks)
        self.assertIn("小红书", post.companies)
        self.assertIn("2026届", post.seasons)
        self.assertTrue(post.needs_ocr)
        self.assertTrue(any("OCR" in f for f in post.quality_flags))

    def test_company_alias_normalization(self) -> None:
        result = classify_title_and_content("字节与B站面经", "阿里和蚂蚁的实习经历，也投了字节跳动")
        self.assertEqual(len(result["companies"]), 4)
        self.assertEqual(set(result["companies"]), {"字节跳动", "哔哩哔哩", "阿里巴巴", "蚂蚁集团"})

    def test_snippet_extraction(self) -> None:
        post = Post(
            title="项目复盘", fingerprint="fp1",
            content="项目经历\n- 用 Redis 缓存高频查询，P95 从 3.2s 降至 1.1s\n感受：要注意口径\n",
        )
        snippets = extract_snippets(post)
        self.assertEqual(len(snippets), 1)
        self.assertEqual(snippets[0].kind, "项目")
        self.assertIn("Redis", snippets[0].tech_stack)
        self.assertTrue(snippets[0].metrics)

    def test_rewrite_fallback_and_thousand_separator(self) -> None:
        post = classify_post(Post(
            title="简历硬伤与改前改后对照", fingerprint="fp_rewrite",
            content="硬伤一：描述堆砌\n改后：\n1. 高并发秒杀：Redis + Lua 原子校验，100 笔订单重放 1,000 次新增 0 笔；\n",
        ))
        snippets = extract_snippets(post)
        self.assertEqual(len(snippets), 1)
        self.assertIn("1,000 次", snippets[0].metrics)
        self.assertIn("Redis", snippets[0].tech_stack)

    def test_end_to_end_sample(self) -> None:
        store = Store(self.base / "hub.db")
        result = run_import(store, [ROOT / "sample_data"], source="sample")
        self.assertEqual(result["read"], 8)
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["inserted"], 7)
        self.assertGreaterEqual(result["snippets"], 8)
        outputs = export_all(store, self.base / "exports")
        for path in outputs.values():
            self.assertTrue(path.exists() and path.stat().st_size > 0)
        stats = store.stats()
        self.assertEqual(sum(stats["content_type"].values()), 7)

    def test_reclassify_is_idempotent(self) -> None:
        store = Store(self.base / "idem.db")
        run_import(store, [ROOT / "sample_data"], source="sample")
        expected = store.stats()["snippets"]
        run_reclassify(store)
        self.assertEqual(store.stats()["snippets"], expected)
        run_reclassify(store)
        self.assertEqual(store.stats()["snippets"], expected)

    def test_nowcoder_html_to_text(self) -> None:
        text = html_to_text("<p>一面：<strong>Redis</strong> 缓存击穿</p><p>手撕 LRU</p>")
        self.assertIn("Redis 缓存击穿", text)
        self.assertIn("手撕 LRU", text)
        self.assertNotIn("<p>", text)

    def test_nowcoder_collect_with_mock(self) -> None:
        """离线验证匿名采集的搜索/详情/增量跳过逻辑，不发出真实网络请求。"""
        collector = NowcoderCollector(delay=0.8)
        search_resp = {"success": True, "code": 0, "data": {"totalPage": 1, "records": [
            {"rc_type": 201, "data": {"contentId": "11", "momentData": {
                "uuid": "abc123", "title": "字节后端面经", "content": "摘要", "createdAt": 1770000000000,
                "userBrief": {"nickname": "作者A"}, "frequencyData": {"likeCnt": 42}}}},
            {"rc_type": 207, "data": {"contentData": {
                "id": "998877", "title": "腾讯 AI 应用面经", "content": "<p>LangGraph 状态机</p>",
                "userBrief": {"nickname": "作者B"}, "frequencyData": {"likeCnt": 15}}}},
        ]}}
        detail_resp = {"success": True, "code": 0, "data": {
            "title": "字节后端面经", "content": "一面：Redis 缓存击穿与 MySQL 索引\n手撕 LRU",
            "createdAt": 1770000000000, "userBrief": {"nickname": "作者A"},
            "frequencyData": {"likeCnt": 42},
        }}

        def fake_request(url: str, payload=None):
            if "pc/search" in url:
                return search_resp
            if "abc123" in url:
                return detail_resp
            return {"success": True, "code": 0, "data": {
                "title": "腾讯 AI 应用面经", "content": "<p>LangGraph 状态机与 RAG 检索</p>",
                "userBrief": {"nickname": "作者B"}, "frequencyData": {"likeCnt": 15},
            }}

        collector._request_json = fake_request  # type: ignore[method-assign]
        posts, report = collector.collect(["后端 面经"], pages=1, max_details=10)
        self.assertEqual(report["fetched"], 2)
        self.assertEqual(posts[0].note_id, "nc:moment:abc123")
        self.assertIn("Redis", posts[0].content)
        self.assertEqual(posts[0].liked_count, 42)
        self.assertTrue(posts[0].publish_time.startswith("2026"))
        self.assertIn("LangGraph", posts[1].content)

        # 第二轮：已入库的指纹应全部跳过
        existing = {p.fingerprint for p in posts}
        posts2, report2 = collector.collect(["后端 面经"], pages=1, max_details=10, existing=existing)
        self.assertEqual(report2["fetched"], 0)
        self.assertEqual(report2["skipped_existing"], 2)

    def test_nowcoder_request_budget_and_rate_limit(self) -> None:
        """单轮请求预算耗尽或命中 429 时立即停止，不继续请求。"""
        calls: list[str] = []

        def fake_urlopen(req, timeout=None):
            calls.append(req.full_url)
            body = json.dumps({"success": True, "code": 0, "data": {"totalPage": 1, "records": []}})
            return io.BytesIO(body.encode("utf-8"))

        collector = NowcoderCollector(delay=0.8, max_requests=3)
        collector._throttle = lambda: None  # type: ignore[method-assign]
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            _, report = collector.collect(["a", "b", "c", "d"], pages=1, max_details=10)
        self.assertEqual(len(calls), 3)
        self.assertEqual(report["requests"], 3)
        self.assertIn("预算上限", report["stopped_reason"])

        def fake_urlopen(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

        guarded = NowcoderCollector(delay=0.8, max_requests=10)
        guarded._throttle = lambda: None  # type: ignore[method-assign]
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            with self.assertRaises(PlatformRateLimit):
                guarded._request_json("https://example.com/api")


if __name__ == "__main__":
    unittest.main()
