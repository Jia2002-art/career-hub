"""投递追踪 Web 接口测试（FastAPI TestClient，临时库，不碰真实数据）。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class ApplicationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.resume_db = d / "resumes.db"
        rs = ResumeStore(self.resume_db)
        r = rs.create_resume("后端简历", "教育经历\n" + "项目经历\n" * 6, "后端开发")
        self.rid = r["id"]
        rs.save_version(self.rid, "教育经历\n" + "项目经历量化\n" * 6, "补充量化指标")
        self.app = create_app(
            db_path=d / "hub.db", resume_db_path=self.resume_db,
            export_dir=d / "exports", raw_dir=d / "raw",
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _create(self, **over) -> dict:
        body = {"company": "字节跳动", "position": "后端开发", "channel": "官网",
                "applied_at": "2026-11-01", "resume_id": self.rid}
        body.update(over)
        res = self.client.post("/api/applications", json=body)
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def test_crud_and_stats_flow(self) -> None:
        a = self._create()
        self.assertEqual(a["resume_version"], 2)
        self.assertEqual(a["resume_label"], "后端简历 v2")
        aid = a["id"]

        listed = self.client.get("/api/applications").json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["drafts"], [])

        # 推进：初筛通过 → 未通过（笔试）→ 恢复进行中 → 直达 Offer
        r = self.client.post(f"/api/applications/{aid}/advance", json={"stage": "screening"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["highest_stage"], "screening")
        r = self.client.post(f"/api/applications/{aid}/fail", json={})
        self.assertEqual(r.json()["outcome"], "rejected")
        self.assertEqual(r.json()["failed_stage"], "written")
        self.assertEqual(r.json()["status_label"], "笔试未通过")
        r = self.client.patch(f"/api/applications/{aid}", json={"outcome": ""})
        self.assertEqual(r.json()["outcome"], "")
        self.assertEqual(r.json()["failed_stage"], "")
        r = self.client.post(f"/api/applications/{aid}/advance", json={"stage": "offer"})
        self.assertEqual(r.json()["outcome"], "offer")

        r = self.client.patch(f"/api/applications/{aid}", json={"company": "字节跳动（抖音）", "note": "改备注"})
        self.assertEqual(r.json()["company"], "字节跳动（抖音）")
        self.assertEqual(r.json()["resume_version"], 2)

        stats = self.client.get("/api/applications/stats").json()
        self.assertEqual(stats["totals"]["applications"], 1)
        self.assertEqual(stats["totals"]["offer"], 1)
        self.assertEqual(stats["by_version"][0]["label"], "后端简历 v2")
        self.assertEqual(stats["by_version"][0]["screening_passed"], 1)
        self.assertEqual(stats["by_version"][0]["version_note"], "补充量化指标")

        # 非法推进 → 400
        r = self.client.post(f"/api/applications/{aid}/advance", json={"stage": "applied"})
        self.assertEqual(r.status_code, 400)

        # 删除
        self.assertTrue(self.client.delete(f"/api/applications/{aid}").json()["deleted"])
        self.assertEqual(self.client.get("/api/applications").json()["total"], 0)

    def test_create_requires_company(self) -> None:
        r = self.client.post("/api/applications", json={"company": "  ", "position": "后端"})
        self.assertEqual(r.status_code, 400)

    def test_capture_draft_confirm_and_duplicate(self) -> None:
        text = "公司：腾讯\n应聘岗位：后端开发工程师\n渠道：内推\n投递日期 2026-12-01"
        res = self.client.post("/api/applications/capture", json={"text": text})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        draft = data["draft"]
        self.assertTrue(draft["needs_review"])
        self.assertEqual(draft["company"], "腾讯")
        self.assertEqual(draft["position"], "后端开发工程师")
        self.assertEqual(draft["channel"], "内推")
        self.assertEqual(draft["applied_at"], "2026-12-01")
        self.assertIsNone(data["duplicate"])

        drafts = self.client.get("/api/applications/drafts").json()
        self.assertEqual(drafts["total"], 1)
        # 草稿不计入统计
        stats = self.client.get("/api/applications/stats").json()
        self.assertEqual(stats["totals"]["applications"], 0)
        self.assertEqual(stats["totals"]["drafts"], 1)

        # 确认草稿：补绑简历版本
        r = self.client.patch(f"/api/applications/{draft['id']}", json={
            "resume_id": self.rid, "resume_version": 2, "needs_review": False,
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["needs_review"])
        stats = self.client.get("/api/applications/stats").json()
        self.assertEqual(stats["totals"]["applications"], 1)
        self.assertEqual(stats["totals"]["drafts"], 0)

        # 再抓一次相同内容 → 提示可能重复
        res2 = self.client.post("/api/applications/capture", json={"text": text}).json()
        self.assertIsNotNone(res2["duplicate"])
        self.assertEqual(res2["duplicate"]["id"], draft["id"])

    def test_csv_export_import_and_options(self) -> None:
        a = self._create(company="美团", position="后端开发", applied_at="2026-11-05")
        self.client.post(f"/api/applications/{a['id']}/advance", json={"stage": "screening"})

        exp = self.client.get("/api/applications/export.csv")
        self.assertEqual(exp.status_code, 200)
        self.assertIn("text/csv", exp.headers["content-type"])
        csv_text = exp.text
        self.assertIn("美团", csv_text)

        # 原样导回 → 全部按重复跳过
        res = self.client.post("/api/applications/import", json={"csv_text": csv_text}).json()
        self.assertEqual(res["imported"], 0)
        self.assertEqual(res["skipped"], 1)

        # 追加一行新公司 → 导入 1
        extra = csv_text.rstrip("\n") + "\n快手,后端开发,内推,2026-11-08,后端简历,1,进行中,applied=passed@2026-11-08,,\n"
        res = self.client.post("/api/applications/import", json={"csv_text": extra}).json()
        self.assertEqual(res["imported"], 1, res)
        items = self.client.get("/api/applications").json()["items"]
        self.assertEqual(len(items), 2)
        kuaishou = [x for x in items if x["company"] == "快手"][0]
        self.assertEqual(kuaishou["resume_version"], 1)

        opts = self.client.get("/api/applications/options").json()
        self.assertEqual(len(opts["resumes"]), 1)
        self.assertEqual(opts["resumes"][0]["current_version"], 2)
        self.assertEqual(len(opts["resumes"][0]["versions"]), 2)
        self.assertIn("官网", opts["channels"])
        self.assertEqual(len(opts["stages"]), 7)


if __name__ == "__main__":
    unittest.main()
