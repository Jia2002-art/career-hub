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
from career_hub.screen_capture import detect_status_signal, extract_fields  # noqa: E402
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
        # 结果类（已通过/已拿到）：阶段语义 = 已通过该阶段，所以「一面通过」推进到一面
        cases = [
            ("恭喜您通过简历初筛，请留意后续通知", "screening"),
            ("您好，您的简历已通过筛选，请预约面试时间", "screening"),
            ("恭喜通过笔试，请准备后续面试", "written"),
            ("您的在线测评已通过", "written"),
            ("恭喜通过一面，即将进入二面安排", "interview1"),
            ("一面通过，等待复试安排", "interview1"),
            ("恭喜，您的一面已通过", "interview1"),
            ("恭喜通过二面，等待终面安排", "interview2"),
            ("恭喜通过终面，HR 将与您沟通 Offer 发放", "final"),
            ("恭喜您获得录用意向书", "offer"),
        ]
        for text, stage in cases:
            with self.subTest(text=text):
                sig = detect_status_signal(text)
                self.assertEqual(sig["action"], "advance", sig)
                self.assertEqual(sig["stage"], stage, sig)
                self.assertTrue(sig["keyword"])

    def test_invite_signals_do_not_mark_passed(self) -> None:
        # 邀约类：约你去面/考，不代表这一轮已经通过
        cases = [
            ("【笔试邀请】腾讯 2027 届校园招聘在线笔试", "written", "笔试邀约"),
            ("面试邀请：字节跳动 后端开发工程师 一面 11月30日", "interview1", "一面邀约"),
            ("面试邀约：诚邀您参加我司二面", "interview2", "二面邀约"),
            ("进入 HR 面，请准备职业规划相关问题", "final", "终面邀约"),
        ]
        for text, stage, label in cases:
            with self.subTest(text=text):
                sig = detect_status_signal(text)
                self.assertEqual(sig["action"], "invite", sig)
                self.assertEqual(sig["stage"], stage, sig)
                self.assertEqual(sig["label"], label, sig)

    def test_email_invitation_fields_and_time(self) -> None:
        # 真实约面邮件（OCR 会把「安排」折行）：公司/岗位/邀约阶段/面试时间都要认出来
        text = "\n".join([
            "贾文聪，您好",
            "感谢关注要务科技！很高兴收到您的简历，想和您就AI应用开发实习生职位安",
            "排一次面试。",
            "·面试日期：2026年12月29日星期二",
            "·面试时间：16:00",
            "·面试形式：视频面试",
            "联系人：俞冬",
            "(系统邮件，请勿直接回复)",
        ])
        fields = extract_fields(text)
        self.assertEqual(fields["company"], "要务科技")
        self.assertEqual(fields["position"], "AI应用开发实习生")
        self.assertEqual(fields["channel"], "邮件")
        sig = detect_status_signal(text)
        self.assertEqual(sig["action"], "invite", sig)
        self.assertEqual(sig["stage"], "interview1", sig)
        self.assertEqual(sig["label"], "一面邀约")
        self.assertEqual(sig["when"], "2026-12-29 16:00")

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

    def test_pass_round_maps_to_same_stage(self) -> None:
        # 「一面通过」= 通过了一面（推进到一面），进入二面由后续「二面邀约」记录
        sig = detect_status_signal("恭喜，您的一面已通过")
        self.assertEqual(sig["action"], "advance")
        self.assertEqual(sig["stage"], "interview1")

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

    def test_no_match_auto_creates_and_applies(self) -> None:
        # 没有已有记录：确认时自动新建，并直接落到对应阶段，不再让用户先手动新建再补流程
        d = self._draft(company="不存在的公司", position="后端开发",
                        signal_action="advance", signal_stage="screening", signal_label="初筛通过")
        prop = d["proposal"]
        self.assertIsNone(prop["matched"])
        self.assertTrue(prop["possible"], prop)
        self.assertTrue(prop["will_create"])
        self.assertIn("未找到已有投递", prop["text"])
        self.assertIn("将新建", prop["text"])
        rec = self.store.confirm(d["id"])
        self.assertEqual(rec["company"], "不存在的公司")
        self.assertEqual(rec["highest_stage"], "screening")
        self.assertEqual([e["stage"] for e in rec["events"] if e["result"] == "passed"],
                         ["applied", "screening"])
        self.assertIsNone(self.store.get(d["id"]))
        self.assertEqual(len(self.store.list(status="all")), 2)
        self.assertEqual(self.store.drafts(), [])

    def test_no_match_invite_auto_creates_with_pending_invite(self) -> None:
        d = self._draft(company="要务科技", position="AI应用开发实习生", applied_at="2026-11-10",
                        signal_action="invite", signal_stage="interview1",
                        signal_label="一面邀约（2026-11-20 16:00）")
        prop = d["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertTrue(prop["will_create"])
        self.assertIn("一面邀约（2026-11-20 16:00）", prop["text"])
        rec = self.store.confirm(d["id"])
        self.assertEqual(rec["company"], "要务科技")
        self.assertEqual(rec["position"], "AI应用开发实习生")
        # 邀约不算通过：最高阶段仍是投递，只是挂了一条待参加的邀约
        self.assertEqual(rec["highest_stage"], "applied")
        self.assertEqual(rec["invited_stage"], "interview1")
        self.assertEqual(rec["invited_label"], "一面邀约（2026-11-20 16:00）")
        self.assertEqual(rec["next_stage"], "interview1")
        self.assertIn("一面邀约（2026-11-20 16:00）", rec["stage_text"])
        invited = [e for e in rec["events"] if e["result"] == "invited"]
        self.assertEqual(len(invited), 1)
        self.assertEqual(invited[0]["stage"], "interview1")

    def test_invite_draft_records_pending_without_passing(self) -> None:
        self.store.advance(self.app["id"], "written", "2026-11-05")  # 笔试已过，待一面
        d = self._draft(signal_action="invite", signal_stage="interview1",
                        signal_label="一面邀约（2026-11-20 16:00）")
        prop = d["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertEqual(prop["matched"]["id"], self.app["id"])
        self.assertIn("一面邀约（2026-11-20 16:00）", prop["text"])
        self.assertIn("仍是", prop["text"])
        rec = self.store.confirm(d["id"])
        self.assertEqual(rec["highest_stage"], "written")  # 没有偷偷记成「一面通过」
        self.assertEqual(rec["invited_stage"], "interview1")
        self.assertEqual(rec["next_stage"], "interview1")
        self.assertEqual(rec["next_stage_label"], "一面")
        self.assertIn("笔试 → 一面邀约（2026-11-20 16:00）", rec["stage_text"])
        self.assertIsNone(self.store.get(d["id"]))
        # 待参加邀约计入漏斗「够到一面」
        funnel = {f["stage"]: f["reached"] for f in self.store.stats()["funnel"]}
        self.assertEqual(funnel["interview1"], 1)

        # 同一邀约再来一次 → 已记录，不重复
        d2 = self._draft(signal_action="invite", signal_stage="interview1",
                         signal_label="一面邀约（2026-11-20 16:00）")
        prop2 = d2["proposal"]
        self.assertFalse(prop2["possible"])
        self.assertIn("已记录", prop2["reason"])
        before = self._count_events(self.app["id"])
        rec2 = self.store.confirm(d2["id"])
        self.assertEqual(self._count_events(self.app["id"]), before)
        self.assertEqual(rec2["highest_stage"], "written")

        # 面完收到「一面通过」→ 才真正推进到一面
        d3 = self._draft(signal_action="advance", signal_stage="interview1", signal_label="一面")
        rec3 = self.store.confirm(d3["id"])
        self.assertEqual(rec3["highest_stage"], "interview1")
        self.assertEqual(rec3["invited_stage"], "")
        self.assertEqual(rec3["stage_text"], "一面 → 待二面")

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

        # 模拟截屏识别到一封面试邀约邮件（文本直接传入，跳过真实截屏/OCR）
        text = "【面试邀请】字节跳动\n感谢关注！想和您就后端开发工程师职位安排一次面试\n面试日期：2026-12-30\n面试时间：14:00"
        res = self.client.post("/api/applications/capture", json={"text": text})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["signal"]["action"], "invite")
        self.assertEqual(body["signal"]["stage"], "interview1")
        self.assertEqual(body["signal"]["when"], "2026-12-30 14:00")
        draft = body["draft"]
        self.assertEqual(draft["kind"], "update")
        self.assertIsNone(body["duplicate"])
        self.assertIn("一面邀约（2026-12-30 14:00）", draft["signal_label"])
        prop = draft["proposal"]
        self.assertTrue(prop["possible"], prop)
        self.assertEqual(prop["matched"]["id"], aid)

        # 草稿阶段统计不变
        stats = self.client.get("/api/applications/stats").json()
        self.assertEqual(stats["totals"]["drafts"], 1)
        self.assertEqual(stats["totals"]["applications"], 1)
        self.assertEqual(stats["funnel"][3]["reached"], 0)  # 尚未确认，不计入

        # 确认（走 PATCH needs_review=false）→ 记邀约到已有记录并消费草稿；不算一面通过
        done = self.client.patch(f"/api/applications/{draft['id']}", json={"needs_review": False})
        self.assertEqual(done.status_code, 200, done.text)
        rec = done.json()
        self.assertEqual(rec["id"], aid)
        self.assertEqual(rec["highest_stage"], "applied")
        self.assertEqual(rec["invited_stage"], "interview1")
        self.assertIn("一面邀约（2026-12-30 14:00）", rec["stage_text"])
        self.assertEqual(self.client.get("/api/applications/drafts").json()["total"], 0)
        lst = self.client.get("/api/applications").json()
        self.assertEqual(lst["total"], 1)
        # 已约面 → 漏斗计入「够到一面」
        self.assertEqual(self.client.get("/api/applications/stats").json()["funnel"][3]["reached"], 1)

        # 再截一次同样的邀约：已记录，提案为「无需重复」
        res2 = self.client.post("/api/applications/capture", json={"text": text})
        draft2 = res2.json()["draft"]
        self.assertEqual(draft2["kind"], "update")
        self.assertFalse(draft2["proposal"]["possible"])
        done2 = self.client.post(f"/api/applications/{draft2['id']}/confirm")
        self.assertEqual(done2.status_code, 200, done2.text)
        self.assertEqual(done2.json()["highest_stage"], "applied")
        self.assertEqual(self.client.get("/api/applications/drafts").json()["total"], 0)

        # 面完收到「一面通过」→ 这时才推进到一面
        res3 = self.client.post("/api/applications/capture", json={
            "text": "字节跳动\n恭喜您的一面已通过，后续安排请留意通知",
        })
        body3 = res3.json()
        self.assertEqual(body3["signal"]["action"], "advance")
        self.assertEqual(body3["signal"]["stage"], "interview1")
        rec3 = self.client.patch(f"/api/applications/{body3['draft']['id']}", json={"needs_review": False}).json()
        self.assertEqual(rec3["id"], aid)
        self.assertEqual(rec3["highest_stage"], "interview1")
        self.assertEqual(rec3["stage_text"], "一面 → 待二面")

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
