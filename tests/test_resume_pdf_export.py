"""ZJU XeLaTeX 简历 PDF 生成与导出接口测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.resume_pdf_export import DEFAULT_TEMPLATE_DIR, markdown_to_zju_tex, render_resume_pdf  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402

SAMPLE_MD = """# 测试同学
求职意向：AI应用开发
138-0000-0000 | test@example.com | 24岁 | 男

## 教育背景
**苏州大学** 软件工程 硕士 2024.09 -- 2027.06

## 实习经历
### 某科技公司 AI应用开发实习生 2026.05 -- 2026.08
- 并行审核工作流设计：基于 **LangGraph** 与 `Python`，耗时从 137s 降至 19s（提速 88%），处理 5800+ 项，字段 `user_id` & `a#b` 均正确转义。

## 技术栈
- 熟悉 Python、FastAPI、LangGraph、RAG 与 SQLite FTS5。
"""


class ResumePdfExportTests(unittest.TestCase):
    def test_markdown_to_zju_tex_escapes_and_maps_icons(self) -> None:
        tex = markdown_to_zju_tex(SAMPLE_MD, include_photo=False)
        self.assertIn(r"\definecolor{CVBlue}{RGB}{23,110,191}", tex)
        self.assertIn(r"\faGraduationCap", tex)
        self.assertIn(r"\faBriefcase", tex)
        self.assertIn(r"\faCogs", tex)
        self.assertIn(r"88\%", tex)
        self.assertIn(r"user\_id", tex)
        self.assertIn(r"\&", tex)
        self.assertIn(r"\#", tex)
        self.assertIn(r"\hfill 2026.05 -- 2026.08", tex)

    def test_real_pdf_render_and_api_attach(self) -> None:
        rendered = render_resume_pdf(
            SAMPLE_MD,
            title="测试简历",
            target_role="AI应用开发",
            template_dir=DEFAULT_TEMPLATE_DIR,
            include_photo=True,
        )
        self.assertTrue(rendered["pdf_bytes"].startswith(b"%PDF-"))
        self.assertGreater(rendered["size"], 5000)
        self.assertGreaterEqual(rendered["pages"], 1)
        self.assertIn(rendered["engine"], ("xelatex-zju", "edge-zju-fallback"))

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
                created = client.post("/api/resumes", json={
                    "title": "秋招简历", "target_role": "AI应用开发", "content": SAMPLE_MD,
                })
                self.assertEqual(created.status_code, 201)
                rid = created.json()["id"]

                exp = client.post(f"/api/resumes/{rid}/versions/1/export-pdf", json={"attach": True, "include_photo": True})
                self.assertEqual(exp.status_code, 200, exp.text)
                body = exp.json()
                self.assertTrue(body["attached"])
                self.assertGreater(body["size"], 5000)

                # 挂载后可直接通过原件接口预览/下载
                pdf_resp = client.get(f"/api/resumes/{rid}/versions/1/file")
                self.assertEqual(pdf_resp.status_code, 200)
                self.assertEqual(pdf_resp.headers["content-type"], "application/pdf")
                self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
