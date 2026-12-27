"""投递追踪：投递记录、阶段推进、漏斗统计、调整建议、CSV 往返与截屏字段抽取。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.applications import (  # noqa: E402
    STAGE_KEYS, STAGE_LABELS, ApplicationStore,
)
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.screen_capture import extract_fields  # noqa: E402


class ApplicationStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.resume_db = d / "resumes.db"
        self.resumes = ResumeStore(self.resume_db)
        r = self.resumes.create_resume("后端简历", "教育经历\n" + "项目经历\n" * 6, "后端开发")
        self.rid = r["id"]
        self.resumes.save_version(self.rid, "教育经历 v2\n" + "项目经历量化\n" * 6, "补充量化指标")
        self.store = ApplicationStore(self.resume_db, resumes=self.resumes)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---------- 基础 CRUD 与阶段 ----------
    def test_create_advance_and_funnel(self) -> None:
        a1 = self.store.create({"company": "字节跳动", "position": "后端开发", "channel": "官网",
                                "applied_at": "2026-11-01", "resume_id": self.rid})
        a2 = self.store.create({"company": "腾讯", "position": "后台开发", "channel": "内推",
                                "applied_at": "2026-11-03", "resume_id": self.rid, "resume_version": 1})
        a3 = self.store.create({"company": "美团", "position": "后端开发", "channel": "官网",
                                "applied_at": "2026-11-05", "resume_id": self.rid})

        # 默认绑定当前版本 v2
        self.assertEqual(a1["resume_version"], 2)
        self.assertEqual(a1["resume_label"], "后端简历 v2")
        self.assertEqual(a1["highest_stage"], "applied")
        self.assertEqual(a1["next_stage"], "screening")
        self.assertEqual(a1["stage_text"], "投递 → 待初筛通过")

        # 推进：a1 初筛通过 → 跳过笔试直接一面
        a1 = self.store.advance(a1["id"], happened_at="2026-11-05")
        self.assertEqual(a1["highest_stage"], "screening")
        a1 = self.store.advance(a1["id"], stage="interview1", happened_at="2026-11-12")
        self.assertEqual(a1["highest_stage"], "interview1")
        self.assertIn("interview1", [e["stage"] for e in a1["events"]])

        # a2 在初筛挂了
        a2 = self.store.mark_failed(a2["id"], happened_at="2026-11-08")
        self.assertEqual(a2["outcome"], "rejected")
        self.assertEqual(a2["failed_stage"], "screening")
        self.assertEqual(a2["status_label"], "初筛未通过")
        self.assertEqual(a2["highest_stage"], "applied")

        # a3 直接拿 offer（跳级）
        a3 = self.store.advance(a3["id"], stage="offer", happened_at="2026-12-01")
        self.assertEqual(a3["outcome"], "offer")
        self.assertEqual(a3["status_label"], "已拿 Offer")

        stats = self.store.stats()
        funnel = {f["stage"]: f for f in stats["funnel"]}
        self.assertEqual([f["stage"] for f in stats["funnel"]], STAGE_KEYS)
        self.assertEqual(funnel["applied"]["reached"], 3)
        self.assertEqual(funnel["screening"]["reached"], 2)   # a1 + a3
        # 漏斗按「最高到达阶段」累计：a1 到一面、a3 直达 offer，都算经过了笔试/一面
        self.assertEqual(funnel["written"]["reached"], 2)     # a1 + a3
        self.assertEqual(funnel["interview1"]["reached"], 2)  # a1 + a3
        self.assertEqual(funnel["interview2"]["reached"], 1)  # a3
        self.assertEqual(funnel["offer"]["reached"], 1)       # a3
        self.assertEqual(funnel["screening"]["from_prev"], round(2 / 3, 3))
        t = stats["totals"]
        self.assertEqual((t["applications"], t["active"], t["offer"], t["rejected"], t["withdrawn"]), (3, 1, 1, 1, 0))

    def test_outcome_reset_and_errors(self) -> None:
        a = self.store.create({"company": "阿里", "position": "Java 开发", "resume_id": self.rid})
        rec = self.store.mark_failed(a["id"])
        self.assertEqual(rec["outcome"], "rejected")
        # 重置为进行中 → failed 事件被清掉
        rec = self.store.update(a["id"], {"outcome": ""})
        self.assertEqual(rec["outcome"], "")
        self.assertEqual(rec["failed_stage"], "")
        self.assertEqual(rec["highest_stage"], "applied")

        with self.assertRaises(ValueError):
            self.store.advance(a["id"], stage="applied")
        with self.assertRaises(ValueError):
            self.store.advance(a["id"], stage="unknown")
        self.store.advance(a["id"], stage="offer")
        with self.assertRaises(ValueError):
            self.store.advance(a["id"])  # 已是 offer
        with self.assertRaises(ValueError):
            self.store.mark_failed(a["id"])  # offer 不能标未通过
        with self.assertRaises(ValueError):
            self.store.create({"company": "  "})

    def test_update_binding_and_applied_event_sync(self) -> None:
        a = self.store.create({"company": "京东", "position": "后端", "resume_id": self.rid})
        self.assertEqual(a["resume_version"], 2)
        # 改绑到 v1
        rec = self.store.update(a["id"], {"resume_id": self.rid, "resume_version": 1, "applied_at": "2026-10-20"})
        self.assertEqual(rec["resume_version"], 1)
        self.assertEqual(rec["resume_label"], "后端简历 v1")
        applied_events = [e for e in rec["events"] if e["stage"] == "applied"]
        self.assertEqual(applied_events[0]["happened_at"], "2026-10-20")
        # 解绑
        rec = self.store.update(a["id"], {"resume_id": ""})
        self.assertIsNone(rec["resume_version"])
        self.assertEqual(rec["resume_label"], "未绑定简历版本")

    def test_version_pinning_survives_new_version(self) -> None:
        a = self.store.create({"company": "拼多多", "position": "服务端", "resume_id": self.rid})
        self.assertEqual(a["resume_version"], 2)
        # 简历继续升到 v3，历史投递仍固定 v2
        self.resumes.save_version(self.rid, "教育经历 v3\n" + "项目经历 v3\n" * 6, "再改一版")
        rec = self.store.get(a["id"])
        self.assertEqual(rec["resume_version"], 2)
        self.assertEqual(rec["resume_label"], "后端简历 v2")

    def test_delete(self) -> None:
        a = self.store.create({"company": "百度", "position": "后端"})
        self.assertTrue(self.store.delete(a["id"]))
        self.assertIsNone(self.store.get(a["id"]))
        self.assertEqual(self.store.stats()["totals"]["applications"], 0)
        self.assertFalse(self.store.delete(a["id"]))

    # ---------- 草稿 ----------
    def test_draft_flow_and_similar(self) -> None:
        draft = self.store.create({"company": "快手", "position": "后端开发", "channel": "官网"},
                                  source="screen_ocr", needs_review=True, ocr_text="识别文本")
        self.assertTrue(draft["needs_review"])
        self.assertEqual(len(self.store.drafts()), 1)
        # 草稿不计入统计
        self.assertEqual(self.store.stats()["totals"]["applications"], 0)
        self.assertEqual(self.store.stats()["totals"]["drafts"], 1)
        # 草稿允许缺公司名
        d2 = self.store.create({"company": ""}, needs_review=True)
        self.assertEqual(d2["company"], "")
        # 确认后计入统计
        self.store.confirm(draft["id"])
        self.assertEqual(self.store.stats()["totals"]["applications"], 1)
        self.assertEqual(len(self.store.drafts()), 1)
        # 查重
        dup = self.store.find_similar("快手", "后端开发")
        self.assertIsNotNone(dup)
        self.assertEqual(dup["id"], draft["id"])
        self.assertIsNone(self.store.find_similar("快手", "产品经理"))
        self.assertIsNone(self.store.find_similar("", "后端开发"))

    # ---------- 统计与建议 ----------
    def test_version_gap_and_bottleneck_suggestions(self) -> None:
        # v1 投 3 份全部初筛挂；v2 投 3 份全部通过初筛，其中 1 份一面通过
        for i in range(3):
            a = self.store.create({"company": f"A{i}", "position": "后端", "channel": "官网",
                                   "applied_at": f"2026-11-0{i + 1}", "resume_id": self.rid, "resume_version": 1})
            self.store.mark_failed(a["id"])
        for i in range(3):
            a = self.store.create({"company": f"B{i}", "position": "后端", "channel": "内推",
                                   "applied_at": f"2026-11-1{i + 1}", "resume_id": self.rid, "resume_version": 2})
            self.store.advance(a["id"])  # 初筛通过
            if i == 0:
                self.store.advance(a["id"], stage="interview1")
        stats = self.store.stats()
        v = {g["version"]: g for g in stats["by_version"]}
        self.assertEqual(v[1]["applications"], 3)
        self.assertEqual(v[1]["screening_passed"], 0)
        self.assertEqual(v[1]["screening_rate"], 0.0)
        self.assertEqual(v[2]["screening_passed"], 3)
        self.assertEqual(v[2]["screening_rate"], 1.0)
        self.assertEqual(v[2]["interview_reached"], 1)
        self.assertTrue(v[2]["is_current"])
        self.assertFalse(v[1]["is_current"])
        self.assertEqual(v[2]["version_note"], "补充量化指标")

        kinds = {s["kind"]: s for s in stats["suggestions"]}
        self.assertIn("version_gap", kinds)
        gap = kinds["version_gap"]
        self.assertEqual(gap["level"], "high")
        self.assertIn("v1", gap["title"])
        self.assertIn("v2", gap["title"])
        self.assertTrue(any("diff" in act for act in gap["actions"]))
        # 初筛环节流失最大：6 投 → 3 过
        self.assertTrue(stats["bottleneck"]["found"])
        self.assertEqual(stats["bottleneck"]["to_stage"], "screening")
        self.assertEqual(stats["bottleneck"]["dropped"], 3)
        self.assertIn("初筛通过", kinds["bottleneck"]["title"])

        # 渠道对比：官网 0/3 vs 内推 3/3
        kinds = {s["kind"]: s for s in stats["suggestions"]}
        self.assertIn("channel_gap", kinds)
        self.assertIn("官网", kinds["channel_gap"]["title"])

        # 按公司/月度
        self.assertEqual(sum(c["applications"] for c in stats["by_company"]), 6)
        self.assertEqual([m["month"] for m in stats["by_month"]], ["2026-11"])
        self.assertEqual(stats["by_month"][0]["screening_passed"], 3)

    def test_no_screening_pass_and_unpinned_and_small_sample(self) -> None:
        for i in range(3):
            a = self.store.create({"company": f"C{i}", "position": "后端", "resume_id": self.rid})
            self.store.mark_failed(a["id"])
        self.store.create({"company": "D", "position": "后端"})  # 未绑定
        stats = self.store.stats()
        kinds = {s["kind"]: s for s in stats["suggestions"]}
        self.assertIn("no_screening_pass", kinds)
        self.assertEqual(kinds["no_screening_pass"]["level"], "high")
        self.assertIn("unpinned", kinds)
        self.assertIn("small_sample", kinds)  # 4 份 < 5，应提示样本少

    def test_stale_detection(self) -> None:
        a = self.store.create({"company": "老公司", "position": "后端", "applied_at": "2026-03-01"})
        rec = self.store.get(a["id"])
        self.assertTrue(rec["stale"])
        self.assertGreater(rec["days_since_last"], 14)
        stats = self.store.stats()
        self.assertEqual(stats["totals"]["stale"], 1)
        self.assertIn("stale", {s["kind"] for s in stats["suggestions"]})
        # 推进到新日期后不再算停滞
        self.store.advance(a["id"], happened_at="2026-12-26")
        rec = self.store.get(a["id"])
        self.assertFalse(rec["stale"])

    # ---------- CSV ----------
    def test_csv_roundtrip_and_dedupe(self) -> None:
        a1 = self.store.create({"company": "字节跳动", "position": "后端开发", "channel": "官网",
                                "applied_at": "2026-11-01", "resume_id": self.rid, "resume_version": 2, "note": "内推码"})
        self.store.advance(a1["id"], happened_at="2026-11-04")
        self.store.advance(a1["id"], stage="interview1", happened_at="2026-11-10")
        a2 = self.store.create({"company": "腾讯", "position": "后台开发", "channel": "内推",
                                "applied_at": "2026-11-02", "resume_id": self.rid, "resume_version": 1})
        self.store.mark_failed(a2["id"], happened_at="2026-11-06")
        a3 = self.store.create({"company": "美团", "position": "后端开发", "applied_at": "2026-11-03",
                                "resume_id": self.rid})
        self.store.advance(a3["id"], stage="offer", happened_at="2026-11-20")

        csv_text = self.store.export_csv()
        self.assertTrue(csv_text.startswith("\ufeff"))
        self.assertIn("公司,岗位,渠道,投递日期,简历,简历版本,结果状态,阶段记录", csv_text)
        self.assertIn("字节跳动", csv_text)

        # 导回全新库
        d2 = Path(self.tmp.name) / "other"
        d2.mkdir()
        r2 = ResumeStore(d2 / "resumes.db")
        r = r2.create_resume("后端简历", "内容" * 10, "后端开发")
        r2.save_version(r["id"], "内容 v2" * 10, "v2")
        s2 = ApplicationStore(d2 / "resumes.db", resumes=r2)
        res = s2.import_csv(csv_text)
        self.assertEqual(res["imported"], 3, res)
        self.assertEqual(res["skipped"], 0)
        self.assertEqual(res["errors"], [])

        items = {x["company"]: x for x in s2.list()}
        self.assertEqual(items["字节跳动"]["highest_stage"], "interview1")
        self.assertEqual(items["字节跳动"]["resume_version"], 2)
        self.assertEqual(items["字节跳动"]["note"], "内推码")
        self.assertEqual(items["腾讯"]["outcome"], "rejected")
        self.assertEqual(items["腾讯"]["failed_stage"], "screening")
        self.assertEqual(items["腾讯"]["resume_version"], 1)
        self.assertEqual(items["美团"]["outcome"], "offer")
        self.assertEqual(items["字节跳动"]["events"][0]["happened_at"], "2026-11-01")

        # 二次导入相同内容全部跳过
        res2 = s2.import_csv(csv_text)
        self.assertEqual(res2["imported"], 0)
        self.assertEqual(res2["skipped"], 3)

        # 未知简历标题给提示但不阻塞
        bad = "公司,岗位,投递日期,简历,简历版本,结果状态\n某公司,后端,2026-12-01,不存在的简历,3,进行中\n,缺公司,2026-12-02,,,进行中\n"
        res3 = s2.import_csv(bad)
        self.assertEqual(res3["imported"], 1)
        self.assertEqual(len(res3["errors"]), 2)  # 未知简历 + 缺公司各一条


class ScreenExtractTests(unittest.TestCase):
    TODAY = date(2026, 12, 27)

    def test_boss_page(self) -> None:
        text = "\n".join([
            "BOSS直聘",
            "字节跳动",
            "后端开发工程师（实习）",
            "北京 海淀区 中关村",
            "20-30K",
            "职位描述",
            "1、负责服务端开发",
            "投递时间：2026-12-20",
        ])
        f = extract_fields(text, today=self.TODAY)
        self.assertEqual(f["company"], "字节跳动")
        self.assertEqual(f["position"], "后端开发工程师（实习）")
        self.assertEqual(f["channel"], "BOSS直聘")
        self.assertEqual(f["applied_at"], "2026-12-20")

    def test_labeled_and_email_and_channel_priority(self) -> None:
        text = "公司：苏州云帆信息科技有限公司\n应聘岗位：AI应用开发工程师\n渠道：内推\n时间：2026/12/18"
        f = extract_fields(text, today=self.TODAY)
        self.assertEqual(f["company"], "苏州云帆信息科技有限公司")
        self.assertEqual(f["position"], "AI应用开发工程师")
        self.assertEqual(f["channel"], "内推")
        self.assertEqual(f["applied_at"], "2026-12-18")

    def test_defaults_when_missing(self) -> None:
        f = extract_fields("一些无关的页面文字\n欢迎使用", today=self.TODAY)
        self.assertEqual(f["company"], "")
        self.assertEqual(f["position"], "")
        self.assertEqual(f["channel"], "")
        self.assertEqual(f["applied_at"], "2026-12-27")

    def test_future_date_ignored(self) -> None:
        # 截止日期在未来，不应被当作投递日期
        f = extract_fields("公司：腾讯\n招聘截止 2027-01-15\n投递日期 2026-12-10", today=self.TODAY)
        self.assertEqual(f["applied_at"], "2026-12-10")


if __name__ == "__main__":
    unittest.main()
