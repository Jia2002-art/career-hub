"""快捷键进程的提示窗文案：新草稿 / 状态更新 / 疑似重复 / 无信号兜底。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.hotkey import describe_capture  # noqa: E402
from career_hub.toast import KIND_ACCENT, Toaster  # noqa: E402


class DescribeCaptureTests(unittest.TestCase):
    def test_new_draft(self) -> None:
        res = {
            "draft": {"company": "字节跳动", "position": "后端开发工程师", "channel": "BOSS直聘", "kind": "new"},
            "duplicate": None,
        }
        msg = describe_capture(res)
        self.assertEqual(msg["title"], "已生成投递草稿")
        self.assertEqual(msg["kind"], "ok")
        self.assertIn("字节跳动 · 后端开发工程师", msg["detail"])
        self.assertIn("渠道：BOSS直聘", msg["detail"])

    def test_new_draft_with_duplicate_warns(self) -> None:
        res = {
            "draft": {"company": "字节跳动", "position": "后端开发工程师", "channel": "", "kind": "new"},
            "duplicate": {"company": "字节跳动", "position": "后端开发", "applied_at": "2026-11-01"},
        }
        msg = describe_capture(res)
        self.assertEqual(msg["kind"], "warn")
        self.assertIn("可能重复", msg["detail"])
        self.assertIn("2026-11-01", msg["detail"])
        self.assertIn("渠道：未识别渠道", msg["detail"])

    def test_update_advance(self) -> None:
        res = {
            "draft": {"company": "百度", "position": "", "kind": "update",
                      "signal_action": "advance", "signal_stage": "interview1", "signal_label": "一面"},
            "duplicate": None,
        }
        msg = describe_capture(res)
        self.assertEqual(msg["title"], "识别为状态更新")
        self.assertEqual(msg["kind"], "info")
        self.assertIn("百度 · 未识别岗位", msg["detail"])
        self.assertIn("推进到「一面」", msg["detail"])

    def test_update_fail(self) -> None:
        res = {
            "draft": {"company": "石化盈科信息技术", "position": "人工智能初级工程师", "kind": "update",
                      "signal_action": "fail", "signal_stage": "", "signal_label": "未通过"},
            "duplicate": None,
        }
        msg = describe_capture(res)
        self.assertIn("未通过", msg["detail"])
        self.assertEqual(msg["kind"], "info")

    def test_missing_company_and_position_are_placeholder(self) -> None:
        msg = describe_capture({"draft": {"kind": "new"}, "duplicate": None})
        self.assertIn("未识别公司 · 未识别岗位", msg["detail"])

    def test_update_without_action_falls_back(self) -> None:
        msg = describe_capture({"draft": {"company": "A 公司", "kind": "update"}})
        self.assertIn("待核对", msg["detail"])


class ToasterFallbackTests(unittest.TestCase):
    def test_kinds_have_accent_colors(self) -> None:
        for k in ("busy", "info", "ok", "warn", "err"):
            self.assertIn(k, KIND_ACCENT)

    def test_show_when_disabled_is_noop(self) -> None:
        import queue
        t = Toaster.__new__(Toaster)  # 不真的起 Tk 窗口
        t._queue = queue.Queue()
        t._on_click = None
        t._width = 360
        t._ok = False
        t.show("x", "y", "not-a-kind", 1.0, clickable=True)  # 不应抛异常
        t.close()
        self.assertTrue(t._queue.empty())


if __name__ == "__main__":
    unittest.main()
