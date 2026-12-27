"""按风格生成简历（风格档案 / 结构化重排 / 规则改写）自测。"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.diagnostician import diagnose  # noqa: E402
from career_hub.mcp_server import MCPServer  # noqa: E402
from career_hub.pipeline import run_import  # noqa: E402
from career_hub.resume_builder import (  # noqa: E402
    STYLE_PROFILES,
    build_resume,
    list_styles,
    parse_sections,
)
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.store import Store  # noqa: E402

DRAFT = (ROOT / "tests" / "fixtures" / "resume_draft.md").read_text(encoding="utf-8")
NUM = re.compile(r"\d[\d,.]*")


def numbers(text: str) -> set[str]:
    return {m.group(0).rstrip(".") for m in NUM.finditer(text)}


class ResumeBuilderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.store = Store(self.base / "hub.db")
        run_import(self.store, [ROOT / "sample_data"], source="sample")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_sections_aliases_and_merge(self) -> None:
        content = (
            "姓名：张三\n"
            "教育背景\n苏州大学 硕士\n"
            "技能清单：熟悉 Java、Redis\n"
            "实习经验\n- 用 Redis 做了缓存\n"
            "项目经验\n- 项目 A\n\n"
            "## 项目经验\n- 项目 B\n"
            "【自我评价】\n踏实肯干\n"
        )
        secs = parse_sections(content)
        titles = [s["title"] for s in secs]
        self.assertEqual(titles, ["基本信息", "教育经历", "专业技能", "实习经历", "项目经历", "自我评价"])
        # 行内「技能清单：…」被拆成标题 + 内容
        skill = next(s for s in secs if s["title"] == "专业技能")
        self.assertEqual(skill["lines"], ["熟悉 Java、Redis"])
        # 同名章节合并
        proj = next(s for s in secs if s["title"] == "项目经历")
        self.assertEqual([ln for ln in proj["lines"] if ln.strip()], ["- 项目 A", "- 项目 B"])

    def test_style_order_and_drop(self) -> None:
        backend = build_resume(DRAFT, "backend-impact", "后端开发", self.store)
        titles = [s["title"] for s in backend["sections"]]
        self.assertNotIn("自我评价", titles)
        self.assertLess(titles.index("专业技能"), titles.index("实习经历"))
        rules = {c["rule"] for c in backend["changes"]}
        self.assertTrue({"S01", "S02", "S03"}.issubset(rules), rules)
        self.assertEqual(backend["stats"]["dropped_sections"], ["自我评价"])

        ai = build_resume(DRAFT, "ai-app", "AI应用开发", self.store)
        ai_titles = [s["title"] for s in ai["sections"]]
        self.assertLess(ai_titles.index("项目经历"), ai_titles.index("实习经历"))
        self.assertEqual(ai["recommended_style"], "ai-app")

        ats = build_resume(DRAFT, "ats-plain", "", self.store)
        ats_titles = [s["title"] for s in ats["sections"]]
        self.assertIn("自我评价", ats_titles)
        ats_rules = {c["rule"] for c in ats["changes"]}
        self.assertNotIn("S01", ats_rules)  # 不改顺序
        self.assertNotIn("S02", ats_rules)  # 不删章节
        self.assertNotIn("S07", ats_rules)  # 不重排句式

    def test_rewrites_do_not_fabricate(self) -> None:
        for style in STYLE_PROFILES:
            res = build_resume(DRAFT, style["id"], "后端开发", self.store)
            # 核心约束：输出里的数字必须全部来自原文（不新增、不改数）
            self.assertTrue(numbers(res["markdown"]) <= numbers(DRAFT), style["id"])
            self.assertTrue(res["markdown"].strip(), style["id"])

    def test_specific_rewrites(self) -> None:
        res = build_resume(DRAFT, "backend-impact", "后端开发", self.store)
        md = res["markdown"]
        # 第一人称 + 口语连接词 + 动词后的「了」
        self.assertIn("开发审核系统的 OCR 识别接口", md)
        self.assertNotIn("我负责开发了", md)
        self.assertNotIn("然后", md)
        # 精通收紧、术语大小写统一、中英文间距
        self.assertNotIn("精通", md)
        self.assertIn("Redis、MySQL、LangGraph", md)
        self.assertIn("参与 Agent 工作流", md)
        self.assertIn("使用 LangGraph 搭建", md)
        # 结果前置：性能指标分句提到句首
        self.assertIn("- 接口 P95 从 620ms 降到 210ms；", md)

        # S07 只认性能/效果类指标：纯计数不算结果，不应被前置
        pure_count = "项目经历\n- 参与 Agent 工作流的设计，使用 LangGraph 搭建 4 个子工作流\n"
        res2 = build_resume(pure_count, "backend-impact", "", self.store)
        self.assertNotIn("；", res2["markdown"])
        self.assertNotIn("S07", {c["rule"] for c in res2["changes"]})

    def test_weak_lead_only_stripped_before_verb(self) -> None:
        content = "项目经历\n- 负责开发订单接口，用 Redis 缓存，P95 从 480ms 降至 290ms\n- 负责订单接口开发\n"
        res = build_resume(content, "backend-impact", "", self.store)
        lines = [ln for ln in res["markdown"].splitlines() if ln.startswith("- ")]
        self.assertIn("开发订单接口", lines[0])  # 「负责开发…」去掉虚词开头
        # 「负责订单接口开发」后面不是动词，保持原样（不虚构成「主导 / 设计」）
        self.assertIn("- 负责订单接口开发", res["markdown"])
        s06 = [c for c in res["changes"] if c["rule"] == "S06"]
        self.assertEqual(len(s06), 1)

    def test_pending_hints(self) -> None:
        content = (
            "实习经历\n"
            "- 负责订单接口开发\n"
            "- 设计并实现了高并发秒杀系统，P95 从 480ms 降至 290ms\n"
            "项目经历\n"
            "- 用 Redis 缓存热点数据并把查询链路从 3 次降到 1 次，P95 从 225ms 降至 144ms，"
            "同时补了布隆过滤器防穿透、随机 TTL 防雪崩、互斥锁防击穿，还写了压测脚本复现整条链路\n"
            "- 用 Redis 做缓存，P95 从 226ms 降至 145ms\n"
            "- 用 Redis 做限流，P95 从 227ms 降至 146ms\n"
            "- 用 Redis 做去重，P95 从 228ms 降至 147ms\n"
        )
        fresh = build_resume(content, "fresh-1page", "", self.store)
        kinds = {(p["kind"], p["section"]) for p in fresh["pending"]}
        self.assertIn(("metric", "实习经历"), kinds)  # 缺指标
        self.assertIn(("tech", "实习经历"), kinds)    # 有指标但缺技术锚点
        self.assertIn(("too_long", "项目经历"), kinds)  # 超出 80 字
        self.assertIn(("density", "项目经历"), kinds)   # 4 条 > 3 条建议
        # 待补项只提示、不改正文：原句仍完整保留在输出里
        self.assertIn("- 负责订单接口开发", fresh["markdown"])

        ats = build_resume(content, "ats-plain", "", self.store)
        self.assertNotIn("too_long", {p["kind"] for p in ats["pending"]})  # 上限 140 字不触发

    def test_styles_catalogue_and_recommendation(self) -> None:
        data = list_styles(self.store)
        ids = [s["id"] for s in data["styles"]]
        self.assertEqual(ids, ["backend-impact", "ai-app", "fresh-1page", "ats-plain"])
        for s in data["styles"]:
            self.assertTrue(s["writing_rules"])
            self.assertIsNotNone(s["example"])  # 库里已有素材片段，可给出范例引用
            self.assertTrue(s["example"]["title"])
        self.assertIn("S07", data["rules"])
        self.assertIn("不新增数字", data["disclaimer"])
        self.assertEqual(build_resume(DRAFT, "backend-impact", "后端开发", self.store)["recommended_style"],
                         "backend-impact")
        self.assertEqual(build_resume(DRAFT, "backend-impact", "", self.store)["recommended_style"], "")
        with self.assertRaises(ValueError):
            build_resume(DRAFT, "no-such-style", "", self.store)

    def test_generated_resume_saves_as_new_version_and_is_diagnosable(self) -> None:
        resumes = ResumeStore(self.base / "resumes.db")
        r = resumes.create_resume("求职简历", DRAFT, "后端开发")
        res = build_resume(DRAFT, "backend-impact", "后端开发", self.store)
        r2 = resumes.save_version(r["id"], res["markdown"], note="按「结果前置风」生成")
        self.assertEqual(r2["current_version"], 2)
        self.assertEqual(len(r2["versions"]), 2)  # 原稿保留，版本只增不改
        diff = resumes.compare(r["id"], 1, 2)
        self.assertGreater(diff["added"], 0)
        report = diagnose(res["markdown"], "后端开发", self.store)
        self.assertIn("score", report)
        self.assertGreater(report["summary"]["entries"], 0)

    def test_mcp_tools(self) -> None:
        server = MCPServer(
            store=self.store,
            resumes=ResumeStore(self.base / "mcp_resumes.db"),
            export_dir=self.base / "exports",
            raw_dir=self.base / "raw",
        )
        names = [t["name"] for t in server.tools()]
        self.assertIn("build_resume", names)
        self.assertIn("list_resume_styles", names)
        # 只读：不带 confirm 字段，直接返回风格清单与生成结果
        styles = server.call_tool("list_resume_styles", {})
        payload = __import__("json").loads(styles["content"][0]["text"])
        self.assertEqual(len(payload["styles"]), 4)
        built = server.call_tool("build_resume", {"content": DRAFT, "style_id": "fresh-1page"})
        body = __import__("json").loads(built["content"][0]["text"])
        self.assertIn("## 实习经历", body["markdown"])
        self.assertIn("changes", body)
        err = server.call_tool("build_resume", {"content": DRAFT, "style_id": "nope"})
        self.assertTrue(err["isError"])


if __name__ == "__main__":
    unittest.main()
