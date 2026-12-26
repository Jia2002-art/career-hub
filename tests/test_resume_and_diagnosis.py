"""简历版本管理与规则诊断自测：python tests/test_resume_and_diagnosis.py -v"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.diagnostician import diagnose  # noqa: E402
from career_hub.pipeline import run_import  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.store import Store  # noqa: E402


class ResumeVersionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.resumes = ResumeStore(self.base / "resumes.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_version_create_save_compare_rollback(self) -> None:
        r = self.resumes.create_resume("我的简历", "实习经历\n- 参与后台开发\n", "后端开发")
        self.assertEqual(r["current_version"], 1)
        self.assertEqual(len(r["versions"]), 1)

        r2 = self.resumes.save_version(r["id"], "实习经历\n- 用 Redis 缓存高频查询，P95 从 3.2s 降至 1.1s\n", "补充量化指标")
        self.assertEqual(r2["current_version"], 2)
        self.assertEqual(len(r2["versions"]), 2)

        diff = self.resumes.compare(r["id"], 1, 2)
        self.assertIsNotNone(diff)
        self.assertGreater(diff["added"], 0)
        self.assertGreater(diff["deleted"], 0)

        r3 = self.resumes.rollback(r["id"], 1)
        self.assertEqual(r3["current_version"], 3)
        self.assertEqual(r3["versions"][0]["content"], "实习经历\n- 参与后台开发\n")
        self.assertEqual(len(r3["versions"]), 3)  # 回滚不删历史

    def test_diagnose_rules_and_reference(self) -> None:
        store = Store(self.base / "hub.db")
        run_import(store, [ROOT / "sample_data"], source="sample")
        weak = (
            "姓名：贾文聪\n"
            "实习经历\n"
            "- 参与公司内部后台系统的日常需求开发与维护，协助团队完成迭代上线\n"
            "项目经历\n"
            "- 精通 Redis、精通 MySQL、精通 Java\n"
            "- 使用 Redis 做缓存，性能提升 50%\n"
        )
        report = diagnose(weak, "后端开发", store)
        rules = {i["rule_id"] for i in report["issues"]}
        self.assertIn("R01", rules)  # 缺量化指标
        self.assertIn("R02", rules)  # 流水账
        self.assertIn("R04", rules)  # 技能夸大
        self.assertIn("R06", rules)  # 口径核对（若指标孤立）
        self.assertLess(report["score"], 100)
        self.assertIn("规则自检分", report["score_note"])
        self.assertIn("entries", report["summary"])

        # 有量化指标且有技术锚点时，R01 不应再命中该条目
        good = (
            "实习经历\n"
            "- 负责订单接口开发，引入 Redis + Lua 原子校验与联合唯一索引兜底，"
            "128 线程压测下 P95 从 3.2s 降至 1.1s，重放 200 次新增 0 笔\n"
        )
        report2 = diagnose(good, "后端开发", store)
        r01 = [i for i in report2["issues"] if i["rule_id"] == "R01"]
        self.assertEqual(len(r01), 0)


if __name__ == "__main__":
    unittest.main()
