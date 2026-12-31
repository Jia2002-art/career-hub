"""浏览器扩展（Manifest V3）智能填表规划与本地桥接接口测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.extension_fill import plan_field_values  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class _FakeLlm:
    def __init__(self, reply_obj: dict) -> None:
        self.reply_obj = reply_obj
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict], tools: list | None = None) -> dict:
        self.calls.append(messages)
        return {"content": json.dumps(self.reply_obj, ensure_ascii=False), "tool_calls": []}


class ExtensionFillUnitTests(unittest.TestCase):
    def test_rules_plus_llm_fallback(self) -> None:
        profile = {
            "name": "张三",
            "phone": "13800138000",
            "email": "zs@example.com",
            "school": "苏州大学",
            "major": "软件工程",
            "degree": "硕士",
            "graduation_year": "2027-06",
            "target_city": "上海",
        }
        controls = [
            {"idx": 0, "kind": "text", "label": "姓名", "placeholder": "请输入姓名"},
            {"idx": 1, "kind": "text", "label": "手机号", "placeholder": ""},
            # 北森式奇葩字段名（规则识别不到，交给 LLM）
            {"idx": 2, "kind": "text", "label": "母校全称（中英文均可）", "placeholder": ""},
            {"idx": 3, "kind": "text", "label": "紧急联系人电话", "placeholder": ""},
        ]
        fake = _FakeLlm({
            "mappings": [
                {"idx": 2, "value": "苏州大学", "reason": "对应 school"},
            ]
        })
        res = plan_field_values(controls, profile, use_llm=True, llm_client=fake)
        self.assertTrue(res["llm_used"])
        self.assertEqual(res["rule_count"], 2)
        self.assertEqual(res["llm_count"], 1)
        by_idx = {p["idx"]: p for p in res["plans"]}
        self.assertEqual(by_idx[0]["value"], "张三")
        self.assertEqual(by_idx[0]["source"], "rule")
        self.assertEqual(by_idx[2]["value"], "苏州大学")
        self.assertEqual(by_idx[2]["source"], "llm")
        # 紧急联系人不在资料里，保留在 manual
        self.assertIn("紧急联系人电话", res["manual"])
        # 只把未匹配的 2 个字段发给 LLM，不浪费 token
        sent = json.loads(fake.calls[0][1]["content"])
        self.assertEqual([f["idx"] for f in sent["fields"]], [2, 3])


class ExtensionApiTests(unittest.TestCase):
    def test_status_plan_and_register_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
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
                st = client.get("/api/extension/status")
                self.assertEqual(st.status_code, 200)
                self.assertTrue(st.json()["ok"])
                self.assertFalse(st.json()["autofill_ready"])

                fields = [
                    dict(section="教育经历", group="第一大学", occurrence=i, label=k, value=v)
                    for i, v in enumerate(["甲", "乙"], 1) for k in ["专业", "研究方向"]
                ]
                for _ in range(2):
                    result = client.post("/api/extension/learn-profile", json={"fields": fields})
                    self.assertEqual(result.status_code, 200, result.text)
                sync = client.get("/api/extension/jah-sync").json()["profile"]
                self.assertEqual([r["major"] for r in sync["education"]], ["甲", "乙"])
                self.assertEqual([r.get("extraFields", {}).get("研究方向") for r in sync["education"]], ["甲", "乙"])

                # 先保存填表资料
                p = client.put("/api/jobs/autofill-profile", json={
                    "name": "李四", "phone": "13900001111", "email": "ls@example.com", "school": "浙江大学",
                })
                self.assertEqual(p.status_code, 200)

                plan = client.post("/api/extension/plan-fill", json={
                    "url": "https://cloud.italent.cn/demo",
                    "title": "投递简历",
                    "use_llm": False,
                    "controls": [
                        {"idx": 0, "kind": "text", "label": "姓名"},
                        {"idx": 1, "kind": "text", "label": "邮箱"},
                    ],
                })
                self.assertEqual(plan.status_code, 200)
                self.assertEqual(plan.json()["rule_count"], 2)

                reg = client.post("/api/extension/register", json={
                    "company": "某科技公司",
                    "position": "AI应用开发",
                    "url": "https://cloud.italent.cn/demo",
                    "channel": "官网",
                })
                self.assertEqual(reg.status_code, 201)
                self.assertEqual(reg.json()["application"]["company"], "某科技公司")

                # 创建简历后，profile-bundle 返回分章节的简历卡片供浮窗点填
                r = client.post("/api/resumes", json={
                    "title": "秋招主简历",
                    "target_role": "AI应用开发",
                    "content": "# 李四\n## 教育背景\n浙江大学 软件工程 硕士\n## 实习经历\n### 某科技公司\n- 负责 LangGraph 多智能体审核系统，耗时降至 19s。",
                })
                self.assertEqual(r.status_code, 201)
                bundle = client.get("/api/extension/profile-bundle")
                self.assertEqual(bundle.status_code, 200)
                bdata = bundle.json()
                self.assertEqual(bdata["resume_title"], "秋招主简历")
                self.assertGreaterEqual(len(bdata["basic_items"]), 4)
                sec_titles = [s["title"] for s in bdata["resume_sections"]]
                self.assertIn("教育背景", sec_titles)
                self.assertIn("实习经历", sec_titles)
                # 尚未上传/生成 PDF 时返回 404
                self.assertEqual(client.get("/api/extension/resume-pdf").status_code, 404)

                # 回写补全资料：标准字段归入主字段，未知字段归入 custom_fields
                learned = client.post("/api/extension/learn-profile", json={
                    "fields": [
                        {"label": "政治面貌", "value": "共青团员"},
                        {"label": "期望月薪", "value": "25k"},
                        {"label": "姓名", "value": "不应该覆盖已有姓名"},
                    ]
                })
                self.assertEqual(learned.status_code, 200)
                ldata = learned.json()
                self.assertIn("political_status", ldata["added_standard"])
                self.assertIn("基本信息·期望月薪", ldata["added_custom"])
                self.assertEqual(ldata["profile"]["name"], "李四")
                self.assertEqual(ldata["profile"]["political_status"], "共青团员")
                self.assertEqual(ldata["profile"]["basic_extra_fields"]["期望月薪"], "25k")

                # Job-Application-Helper 一键同步载荷
                jah = client.get("/api/extension/jah-sync")
                self.assertEqual(jah.status_code, 200)
                jdata = jah.json()
                self.assertTrue(jdata["ok"])
                self.assertEqual(jdata["profile"]["personal"]["name"], "李四")
                self.assertGreaterEqual(len(jdata["profile"]["education"]), 1)
                self.assertGreaterEqual(len(jdata["profile"]["experience"]), 1)


if __name__ == "__main__":
    unittest.main()
