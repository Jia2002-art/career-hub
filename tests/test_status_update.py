"""截屏「状态更新」识别：信号判定、已有投递匹配、建议动作、确认后更新与接口链路。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from career_hub.applications import ApplicationStore  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.screen_capture import detect_status_signal  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class DetectSignalTests(unittest.TestCase):
    def test_new_application_text_has_no_signal(self) -> None:
        for text in (
            "投递成功\n感谢您投递字节跳动后端开发工程师岗位，我们已收到您的简历",
            "申请已提交\n字节跳动 · 后端开发\n投递时间：2026-11-01",
            "职位详情\n岗位职责\n负责后端服务研发\n立即投递",
        ):
            with self.subTest(text=text[:12]):
                self.assertEqual(detect_status_signal(text)["action"], "")

    def test_stage_advance_signals(self) -> None:
        cases = [
            ("恭喜您通过简历初筛，请留意后续通知", "screening"),
            ("【笔试邀请】腾讯 2027 届校园招聘在线笔试", "written"),
            ("您好，您的简历已通过筛选，请预约面试时间", "interview1"),
            ("面试邀请：字节跳动 后端开发工程师 一面 11月30日", "interview1"),
            ("恭喜通过一面，即将进入二面安排", "interview2"),
            ("一面通过，等待复试安排", "interview2"),
            ("进入 HR 面，请准备职业规划相关问题", "final"),
            ("恭喜通过终面，HR 将与您沟通 Offer 发放", "offer"),
            ("恭喜您获得录用意向书", "offer"),
        ]
        for text, stage in cases:
            with self.subTest(text=text):
                sig = detect_status_signal(text)
                self.assertEqual(sig["action"], "advance", sig)
                self.assertEqual(sig["stage"], stage, sig)
                self.assertTrue(sig["keyword"])

    def test_rejection_signals(self) -> None:
        for text in (
            "很遗憾，您未能通过本次一面面试",
            "感谢信\n感谢您参加我司面试，经过综合评估，您的背景与该岗位暂不匹配",
            "您的简历已进入人才库，后续有合适岗位会再联系您",
            "经评估，您的申请未能进入下一轮，流程已结束",
        ):
            with self.subTest(text=text[:14]):
                sig = detect_status_signal(text)
                self.assertEqual(sig["action"], "fail", sig)
                self.assertEqual(sig["label"], "未通过")

    def test_pass_round_maps_to_next_stage(self) -> None:
        # 「一面通过」代表进入二面，而不是停在「一面」
        sig = detect_status_signal("恭喜，您的一面已通过")
        self.assertEqual(sig["action"], "advance")
        self.assertEqual(sig["stage"], "interview2")

    def test_reject_wins_over_stage_mention(self) -> None:
        sig = detect_status_signal("很遗憾，您未能通过二面，感谢您的关注")
        self.assertEqual(sig["action"], "fail")


class UpdateDraftStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        db = d / "resumes.db"
        self.resumes = ResumeStore(db)
        r = self.resumes.create_resume("后端简历", "教育经历\n" + "项目经历\n" * 6, "后端开发")
        self.rid = r["id"]
        self.store = ApplicationStore(db, resumes=self.resumes)
        self.app = self.store.create({
            "company": "字节跳动", "position": "后端开发", "channel": "官网",
            "applied_at": "2026-11-01", "resume_id": self.rid,
        })

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _draft(self, **over) -> dict:
        payload = {
            "company": "字节跳动", "position": "后端开发", "channel": "邮件",
            "applied_at": "2026-11-10", "kind": "update",
            "signal_action": "advance", "signal_stage": "screening", "signal_label": "初筛通过",
        }
        payload.update(over)
        return self.store.create(payload, source="screen_ocr", needs_review=True, ocr_text="...")

    def _count_events(self, app_id: str) -> int:
        return len(self.store.get(app_id)["events"])

    def test_advance_draft_matches_and_updates_existing(self) -> None:
        d = self._draft()
        self.assertEqual(d["kind"], "update")
        self.assertTrue(d["needs_review"])
        prop = d["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertEqual(prop["matched"]["id"], self.app["id"])
        self.assertIn("初筛通过", prop["text"])
        # 草稿不进列表统计，只出现在 drafts 里
        self.assertEqual([x["id"] for x in self.store.list()], [self.app["id"]])
        self.assertEqual([x["id"] for x in self.store.drafts()], [d["id"]])

        rec = self.store.confirm(d["id"])
        self.assertIsNotNone(rec)
        self.assertEqual(rec["id"], self.app["id"])
        self.assertEqual(rec["highest_stage"], "screening")
        ev = [e for e in rec["events"] if e["stage"] == "screening"][-1]
        self.assertEqual(ev["happened_at"], "2026-11-10")
        self.assertIn("截屏识别", ev["note"])
        # 草稿已消费掉
        self.assertIsNone(self.store.get(d["id"]))
        self.assertEqual(self.store.drafts(), [])
        # 再确认同一笔投递的更高阶段
        d2 = self._draft(signal_stage="interview1", signal_label="一面")
        rec2 = self.store.confirm(d2["id"])
        self.assertEqual(rec2["highest_stage"], "interview1")
        self.assertEqual(self._count_events(self.app["id"]), 3)  # applied + screening + interview1

    def test_fail_draft_marks_failed_on_next_stage(self) -> None:
        self.store.advance(self.app["id"], "interview1", "2026-11-05")
        d = self._draft(signal_action="fail", signal_stage="", signal_label="未通过")
        prop = d["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertIn("二面未通过", prop["text"])
        rec = self.store.confirm(d["id"])
        self.assertEqual(rec["outcome"], "rejected")
        self.assertEqual(rec["failed_stage"], "interview2")
        self.assertEqual(rec["status_label"], "二面未通过")

    def test_already_reached_is_noop_and_draft_removed(self) -> None:
        self.store.advance(self.app["id"], "interview1", "2026-11-05")
        before = self._count_events(self.app["id"])
        d = self._draft(signal_stage="interview1", signal_label="一面")
        prop = d["proposal"]
        self.assertFalse(prop["possible"])
        self.assertIn("一面", prop["reason"])
        rec = self.store.confirm(d["id"])
        self.assertEqual(rec["id"], self.app["id"])
        self.assertEqual(self._count_events(self.app["id"]), before)
        self.assertIsNone(self.store.get(d["id"]))

    def test_no_match_can_become_new_application(self) -> None:
        d = self._draft(company="不存在的公司")
        prop = d["proposal"]
        self.assertFalse(prop["possible"])
        self.assertIsNone(prop["matched"])
        self.assertIn("没找到", prop["reason"])
        with self.assertRaises(ValueError):
            self.store.confirm(d["id"])
        # 改为新增投递
        conv = self.store.update(d["id"], {"kind": "new", "signal_action": ""})
        self.assertEqual(conv["kind"], "new")
        done = self.store.update(d["id"], {"needs_review": False})
        self.assertFalse(done["needs_review"])
        self.assertEqual(done["company"], "不存在的公司")
        self.assertEqual(done["highest_stage"], "applied")
        self.assertEqual(self.store.list(status="all").__len__(), 2)
        self.assertEqual(self.store.drafts(), [])

    def test_rejected_match_not_reopened_by_advance(self) -> None:
        self.store.mark_failed(self.app["id"], "2026-11-03")
        d = self._draft(signal_stage="written", signal_label="笔试")
        prop = d["proposal"]
        self.assertFalse(prop["possible"])
        self.assertIn("未通过", prop["reason"])
        # 编辑公司后重新匹配不可行；直接丢弃草稿不影响原记录
        self.store.delete(d["id"])
        self.assertEqual(self.store.get(self.app["id"])["outcome"], "rejected")

    def test_editing_draft_fields_recomputes_proposal(self) -> None:
        other = self.store.create({"company": "腾讯", "position": "后台开发", "applied_at": "2026-11-02"})
        d = self._draft(company="腾讯", position="后台开发")
        self.assertEqual(d["proposal"]["matched"]["id"], other["id"])
        # 改成匹配第一家（字节跳动 后端开发）
        edited = self.store.update(d["id"], {"company": "字节跳动", "position": "后端开发"})
        self.assertEqual(edited["proposal"]["matched"]["id"], self.app["id"])
        # 手动调整动作与阶段
        edited = self.store.update(d["id"], {"signal_action": "advance", "signal_stage": "written"})
        self.assertIn("笔试", edited["proposal"]["text"])


class CaptureUpdateApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.app = create_app(
            db_path=d / "hub.db", resume_db_path=d / "resumes.db",
            export_dir=d / "exports", raw_dir=d / "raw",
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_capture_status_update_then_confirm(self) -> None:
        created = self.client.post("/api/applications", json={
            "company": "字节跳动", "position": "后端开发工程师", "channel": "官网",
            "applied_at": "2026-11-01",
        })
        self.assertEqual(created.status_code, 201, created.text)
        aid = created.json()["id"]

        # 模拟截屏识别到一封面试邀请（文本直接传入，跳过真实截屏/OCR）
        text = "【面试邀请】字节跳动\n恭喜您通过简历筛选，诚邀您参加一面面试\n应聘岗位：后端开发工程师\n面试时间：2026-12-30 14:00"
        res = self.client.post("/api/applications/capture", json={"text": text})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["signal"]["action"], "advance")
        self.assertEqual(body["signal"]["stage"], "interview1")
        draft = body["draft"]
        self.assertEqual(draft["kind"], "update")
        self.assertIsNone(body["duplicate"])
        prop = draft["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertEqual(prop["matched"]["id"], aid)

        # 草稿阶段统计不变
        stats = self.client.get("/api/applications/stats").json()
        self.assertEqual(stats["totals"]["drafts"], 1)
        self.assertEqual(stats["totals"]["applications"], 1)
        self.assertEqual(stats["funnel"][3]["reached"], 0)  # 尚未计入一面

        # 确认（走 PATCH needs_review=false）→ 更新到已有记录并消费草稿
        done = self.client.patch(f"/api/applications/{draft['id']}", json={"needs_review": False})
        self.assertEqual(done.status_code, 200, done.text)
        rec = done.json()
        self.assertEqual(rec["id"], aid)
        self.assertEqual(rec["highest_stage"], "interview1")
        self.assertEqual(self.client.get("/api/applications/drafts").json()["total"], 0)
        lst = self.client.get("/api/applications").json()
        self.assertEqual(lst["total"], 1)

        # 再截一次同样的邀请：已到一面，提案为「无需变更」
        res2 = self.client.post("/api/applications/capture", json={"text": text})
        draft2 = res2.json()["draft"]
        self.assertEqual(draft2["kind"], "update")
        self.assertFalse(draft2["proposal"]["possible"])
        done2 = self.client.post(f"/api/applications/{draft2['id']}/confirm")
        self.assertEqual(done2.status_code, 200, done2.text)
        self.assertEqual(done2.json()["highest_stage"], "interview1")
        self.assertEqual(self.client.get("/api/applications/drafts").json()["total"], 0)

    def test_capture_rejection_email(self) -> None:
        created = self.client.post("/api/applications", json={
            "company": "腾讯", "position": "后台开发", "applied_at": "2026-11-01",
        }).json()
        text = "腾讯\n感谢信\n同学你好，很遗憾您未能通过本次笔试，祝求职顺利"
        res = self.client.post("/api/applications/capture", json={"text": text}).json()
        self.assertEqual(res["signal"]["action"], "fail")
        draft = res["draft"]
        self.assertEqual(draft["kind"], "update")
        self.assertTrue(draft["proposal"]["possible"], draft["proposal"])
        done = self.client.patch(f"/api/applications/{draft['id']}", json={"needs_review": False}).json()
        self.assertEqual(done["id"], created["id"])
        self.assertEqual(done["outcome"], "rejected")

    def test_capture_plain_application_stays_new(self) -> None:
        text = "投递成功\n感谢您投递字节跳动后端开发工程师岗位，我们已收到您的简历"
        res = self.client.post("/api/applications/capture", json={"text": text}).json()
        self.assertEqual(res["signal"]["action"], "")
        self.assertEqual(res["draft"]["kind"], "new")
        self.assertNotIn("proposal", res["draft"])


if __name__ == "__main__":
    unittest.main()
