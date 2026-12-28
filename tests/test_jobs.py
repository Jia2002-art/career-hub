"""职位推荐离线自测：解析、去重、屏蔽、半自动投递与 Web 接口。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.applications import ApplicationStore  # noqa: E402
from career_hub.jobs import (  # noqa: E402
    JobStore, fingerprint, norm_company, norm_position, parse_rows, read_source,
)
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_json_array_and_wrapped(self) -> None:
        rows = parse_rows(json.dumps([
            {"公司": "字节跳动", "岗位": "后端开发", "投递链接": "https://jobs.bytedance.com/a", "内推码": "BD1"},
            {"company": "腾讯", "position": "AI 应用开发"},
        ], ensure_ascii=False))
        self.assertEqual(rows[0]["company"], "字节跳动")
        self.assertEqual(rows[0]["url"], "https://jobs.bytedance.com/a")
        self.assertEqual(rows[0]["referral_code"], "BD1")
        self.assertEqual(rows[1]["company"], "腾讯")
        wrapped = parse_rows(json.dumps({"data": [{"company": "阿里", "position": "算法"}]}, ensure_ascii=False))
        self.assertEqual(wrapped[0]["company"], "阿里")

    def test_csv_tsv_markdown_and_html(self) -> None:
        csv_text = "公司,岗位,工作地点\n美团,后端开发,北京\n"
        self.assertEqual(parse_rows(csv_text)[0]["location"], "北京")
        tsv_text = "公司\t岗位\n拼多多\tAI 应用\n"
        self.assertEqual(parse_rows(tsv_text)[0]["company"], "拼多多")
        md = "| 公司 | 岗位 | 内推码 |\n|---|---|---|\n| 华为 | 软件开发 | HW26 |\n"
        self.assertEqual(parse_rows(md)[0]["referral_code"], "HW26")
        html = "<table><tr><th>公司</th><th>岗位</th></tr><tr><td>小米</td><td>前端</td></tr></table>"
        self.assertEqual(parse_rows(html)[0]["company"], "小米")

    def test_field_map_and_normalization(self) -> None:
        rows = parse_rows(json.dumps([{"企业名": "某厂", "职位名": "研发"}], ensure_ascii=False),
                          "json", {"company": "企业名", "position": "职位名"})
        self.assertEqual((rows[0]["company"], rows[0]["position"]), ("某厂", "研发"))
        self.assertEqual(norm_company("字节跳动（北京）有限公司"), "字节跳动")
        self.assertEqual(norm_position("AI 应用开发 (校招)"), "ai应用开发")
        self.assertEqual(fingerprint("A", "B", "https://x.com/1"), fingerprint("A", "B2", "https://x.com/1"))


class JobStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.resumes = ResumeStore(base / "resumes.db")
        self.apps = ApplicationStore(base / "resumes.db", resumes=self.resumes)
        self.jobs = JobStore(base / "jobs.db", applications=self.apps, resumes=self.resumes)
        self.csv_path = base / "source.csv"
        self.csv_path.write_text(
            "公司,岗位,链接,内推码,工作地点\n"
            "字节跳动,后端开发,https://jobs.bytedance.com/1,BD26,北京\n"
            "腾讯,AI 应用开发,https://join.qq.com/2,TX26,深圳\n"
            "美团,算法工程师,https://zhaopin.meituan.com/3,,北京\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fetch_source_dedup_and_latest_order(self) -> None:
        src = self.jobs.add_source({"name": "内推表", "url": str(self.csv_path)})
        r1 = self.jobs.fetch_source(src["id"])
        self.assertEqual((r1["status"], r1["added"], r1["invalid"]), ("ok", 3, 0))
        r2 = self.jobs.fetch_source(src["id"])
        self.assertEqual(r2["duplicate"], 3)
        self.assertEqual(r2["added"], 0)
        rec = self.jobs.recommendations()
        self.assertEqual(rec["total"], 3)
        self.assertEqual(rec["items"][0]["company"], "美团")  # 最新优先：最后导入的排前

    def test_dedup_against_applied_and_block(self) -> None:
        self.apps.create({"company": "字节跳动", "position": "后端开发", "applied_at": "2026-12-01"})
        src = self.jobs.add_source({"name": "表", "url": str(self.csv_path)})
        stats = self.jobs.fetch_source(src["id"])
        self.assertEqual(stats["added"], 2)  # 已投递的字节跳动被去重
        rec = self.jobs.recommendations()
        self.assertEqual(rec["stats"]["dedup_applied"], 1)
        self.assertEqual(rec["total"], 2)

        self.jobs.block_company("腾讯（深圳）", "不感兴趣")
        rec2 = self.jobs.recommendations()
        self.assertEqual(rec2["total"], 1)
        self.assertEqual(rec2["stats"]["blocked_companies"], 1)
        job = rec2["items"][0]
        self.assertEqual(job["company"], "美团")
        self.assertTrue(self.jobs.unblock_company(norm_company("腾讯")))
        self.assertEqual(self.jobs.recommendations()["total"], 2)

    def test_apply_assist_and_register_feeds_dedup(self) -> None:
        src = self.jobs.add_source({"name": "表", "url": str(self.csv_path)})
        self.jobs.fetch_source(src["id"])
        job = next(x for x in self.jobs.recommendations()["items"] if x["company"] == "腾讯")
        assist = self.jobs.apply_assist(job["id"])
        self.assertIn("TX26", assist["clipboard"])
        self.assertEqual(assist["url"], "https://join.qq.com/2")
        self.assertEqual(len(assist["checklist"]), 3)

        app = self.jobs.register_application(job["id"], {"channel": "内推"})
        self.assertEqual(app["company"], "腾讯")
        self.assertEqual(app["source"], "job_recommend")
        self.assertEqual(self.jobs.recommendations()["total"], 2)
        self.assertEqual(self.jobs.recommendations()["stats"]["dedup_applied"], 1)

    def test_read_source_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            read_source("data/jobs/not_exist.csv")
        self.assertIn("字节跳动", read_source(str(self.csv_path)))


class JobApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.csv_path = base / "jobs.csv"
        self.csv_path.write_text("公司,岗位,链接,内推码\n字节跳动,后端开发,https://a.com/1,BD26\n", encoding="utf-8")
        self.app = create_app(
            db_path=base / "posts.db", resume_db_path=base / "resumes.db",
            export_dir=base / "exports", raw_dir=base / "raw",
            chat_db_path=base / "chat.db", llm_config_path=base / "llm.json",
            jobs_db_path=base / "jobs.db",
        )
        from fastapi.testclient import TestClient
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_jobs_api_flow(self) -> None:
        src = self.client.post("/api/jobs/sources",
                               json={"name": "测试源", "url": str(self.csv_path)})
        self.assertEqual(src.status_code, 201)
        sid = src.json()["id"]
        fetched = self.client.post(f"/api/jobs/sources/{sid}/fetch")
        self.assertEqual(fetched.json()["added"], 1)
        recs = self.client.get("/api/jobs/recommendations").json()
        self.assertEqual(recs["total"], 1)
        jid = recs["items"][0]["id"]

        assist = self.client.get(f"/api/jobs/{jid}/apply-assist").json()
        self.assertIn("BD26", assist["clipboard"])
        blocked = self.client.post("/api/jobs/block", json={"company": "字节跳动"})
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 0)
        self.assertEqual(len(self.client.get("/api/jobs/blocked").json()["items"]), 1)
        self.assertTrue(self.client.delete("/api/jobs/block/字节跳动").json()["deleted"])
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 1)

        reg = self.client.post(f"/api/jobs/{jid}/register", json={"channel": "内推"})
        self.assertEqual(reg.status_code, 200)
        self.assertEqual(reg.json()["application"]["company"], "字节跳动")
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 0)
        self.assertTrue(self.client.delete(f"/api/jobs/sources/{sid}").json()["deleted"])


if __name__ == "__main__":
    unittest.main()
