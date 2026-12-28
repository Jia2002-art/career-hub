"""定时更新调度器与 Web 接口测试（帖子库 + 职位推荐）。"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.scheduler import AutoUpdateScheduler  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class SchedulerUnitTests(unittest.TestCase):
    def test_defaults_clamping_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "scheduler.json"
            sched = AutoUpdateScheduler(config_path=cfg_path)
            st = sched.get_all()
            self.assertFalse(st["posts"]["enabled"])
            self.assertFalse(st["jobs"]["enabled"])

            # 超界参数自动收紧到保守护栏内
            updated = sched.update("posts", {
                "enabled": True,
                "interval_minutes": 5,
                "queries": "后端 面经，AI应用 面经，算法 面经，第四个应丢弃",
                "max_details": 99,
                "max_requests": 99,
                "delay": 0.2,
                "no_tag": True,
            })
            self.assertTrue(updated["enabled"])
            self.assertEqual(updated["interval_minutes"], 30)
            self.assertEqual(updated["queries"], ["后端 面经", "AI应用 面经", "算法 面经"])
            self.assertEqual(updated["max_details"], 10)
            self.assertEqual(updated["max_requests"], 16)
            self.assertEqual(updated["delay"], 2.0)
            self.assertTrue(updated["next_run_at"])

            # 重建实例后配置持久化保留
            sched2 = AutoUpdateScheduler(config_path=cfg_path)
            self.assertTrue(sched2.get_task("posts")["enabled"])
            self.assertEqual(sched2.get_task("posts")["queries"], ["后端 面经", "AI应用 面经", "算法 面经"])

            # 关闭后清空 next_run_at
            closed = sched2.update("posts", {"enabled": False})
            self.assertEqual(closed["next_run_at"], "")

    def test_run_now_and_prevent_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "scheduler.json"
            started = threading.Event()
            release = threading.Event()

            def slow_runner(_cfg: dict) -> dict:
                started.set()
                release.wait(timeout=3.0)
                return {"status": "ok", "summary": "新增 2 条"}

            sched = AutoUpdateScheduler(config_path=cfg_path, runners={"jobs": slow_runner})
            sched.update("jobs", {"enabled": True, "interval_minutes": 60})

            out: list[dict] = []
            t = threading.Thread(target=lambda: out.append(sched.run_now("jobs")))
            t.start()
            self.assertTrue(started.wait(timeout=2.0))
            with self.assertRaises(RuntimeError):
                sched.run_now("jobs")
            release.set()
            t.join(timeout=2.0)

            self.assertEqual(out[0]["last_status"], "ok")
            self.assertEqual(out[0]["last_summary"], "新增 2 条")
            self.assertTrue(out[0]["last_run_at"])
            self.assertTrue(out[0]["next_run_at"])

    def test_check_due_triggers_overdue_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "scheduler.json"
            done = threading.Event()

            def runner(_cfg: dict) -> dict:
                done.set()
                return {"status": "ok", "summary": "定时拉取成功"}

            sched = AutoUpdateScheduler(config_path=cfg_path, runners={"jobs": runner})
            sched.update("jobs", {"enabled": True, "interval_minutes": 30})
            future = datetime.now() + timedelta(minutes=31)
            due = sched.check_due(now=future)
            self.assertEqual(due, ["jobs"])
            self.assertTrue(done.wait(timeout=2.0))
            # 等待后台线程写回状态
            for _ in range(30):
                if sched.get_task("jobs")["last_summary"] == "定时拉取成功":
                    break
                time.sleep(0.05)
            self.assertEqual(sched.get_task("jobs")["last_status"], "ok")


class SchedulerApiTests(unittest.TestCase):
    def test_schedule_endpoints_and_jobs_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            jobs_json = base / "jobs.json"
            jobs_json.write_text(json.dumps([
                {"company": "字节跳动", "position": "后端实习生", "url": "https://example.com/1"},
            ], ensure_ascii=False), encoding="utf-8")

            app = create_app(
                db_path=base / "hub.db",
                resume_db_path=base / "resumes.db",
                export_dir=base / "exports",
                raw_dir=base / "raw",
                chat_db_path=base / "chat.db",
                llm_config_path=base / "llm.json",
                jobs_db_path=base / "jobs.db",
                autofill_profile_path=base / "autofill.json",
                scheduler_path=base / "scheduler.json",
                start_scheduler=False,
            )
            with TestClient(app) as client:
                r = client.get("/api/schedules")
                self.assertEqual(r.status_code, 200)
                self.assertIn("posts", r.json())
                self.assertIn("jobs", r.json())

                # 先添加一个本地 JSON 职位源
                s = client.post("/api/jobs/sources", json={
                    "name": "测试本地源", "url": str(jobs_json), "kind": "json",
                })
                self.assertEqual(s.status_code, 201)

                # 更新 jobs 定时配置
                u = client.put("/api/schedules/jobs", json={
                    "enabled": True, "interval_minutes": 120, "sync_docs": False,
                })
                self.assertEqual(u.status_code, 200)
                self.assertTrue(u.json()["enabled"])
                self.assertEqual(u.json()["interval_minutes"], 120)

                # 立即执行一次 jobs 定时任务
                run = client.post("/api/schedules/jobs/run")
                self.assertEqual(run.status_code, 200)
                data = run.json()
                self.assertEqual(data["last_status"], "ok")
                self.assertIn("新增 1 条", data["last_summary"])

                # 未知任务返回 404
                self.assertEqual(client.put("/api/schedules/unknown", json={"enabled": True}).status_code, 404)
                self.assertEqual(client.post("/api/schedules/unknown/run").status_code, 404)


if __name__ == "__main__":
    unittest.main()
