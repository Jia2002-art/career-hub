"""简历 PDF 上传与版本管理自测：python -m unittest tests.test_resume_pdf -v

PDF 用 PyMuPDF 现场生成（含中文），扫描件用无文字层的占位页面 + 注入假 OCR 验证回退逻辑，
不依赖真实 OCR 模型，也不访问网络。
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from career_hub.resume_pdf import PdfError, clean_filename, extract_pdf  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402

try:
    import pymupdf as fitz  # type: ignore
except Exception:  # pragma: no cover
    try:
        import fitz  # type: ignore
    except Exception:  # pragma: no cover
        fitz = None

SAMPLE = (
    "贾文聪\n"
    "求职意向：AI 应用开发\n"
    "实习经历\n"
    "- 负责报名材料审核系统，OCR + Agent + LLM，引入 Redis 缓存，P95 从 3.2s 降至 0.8s\n"
    "项目经历\n"
    "- EHR 多 Agent 平台：4 个子工作流，支持 HITL、幂等与字段脱敏\n"
)


def make_pdf(text: str = SAMPLE, pages: int = 1) -> bytes:
    doc = fitz.open()
    for _ in range(pages):
        page = doc.new_page(width=595, height=842)
        page.insert_textbox(fitz.Rect(46, 46, 549, 800), text, fontsize=11, fontname="china-s")
    data = doc.tobytes()
    doc.close()
    return data


def make_scanned_pdf() -> bytes:
    """只有图形、没有文字层的 PDF，模拟扫描件。"""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(fitz.Rect(60, 60, 530, 300), color=(0.2, 0.2, 0.2), fill=(0.95, 0.95, 0.95))
    data = doc.tobytes()
    doc.close()
    return data


@unittest.skipIf(fitz is None, "未安装 PyMuPDF")
class PdfExtractTests(unittest.TestCase):
    def test_extract_chinese_text(self) -> None:
        meta = extract_pdf(make_pdf(), r"C:\Users\x\贾文聪-简历.pdf")
        self.assertIn("贾文聪", meta["text"])
        self.assertIn("Redis", meta["text"])
        self.assertIn("P95", meta["text"])
        self.assertEqual(meta["pages"], 1)
        self.assertFalse(meta["ocr_used"])
        self.assertEqual(meta["filename"], "贾文聪-简历.pdf")
        self.assertGreater(meta["chars"], 30)
        self.assertEqual(len(meta["sha256"]), 64)
        self.assertEqual(meta["size"], len(make_pdf()))

    def test_multi_page_text(self) -> None:
        pdf = make_pdf(SAMPLE, pages=2)
        meta = extract_pdf(pdf, "两页.pdf")
        self.assertEqual(meta["pages"], 2)
        self.assertEqual(meta["text"].count("实习经历"), 2)

    def test_reject_bad_input(self) -> None:
        with self.assertRaises(PdfError):
            extract_pdf(b"", "a.pdf")
        with self.assertRaises(PdfError):
            extract_pdf(b"not a pdf at all", "a.pdf")
        with self.assertRaises(PdfError):
            extract_pdf(b"%PDF-1.4\n" + b"0" * (15 * 1024 * 1024), "big.pdf")

    def test_reject_encrypted_pdf(self) -> None:
        doc = fitz.open(stream=make_pdf(), filetype="pdf")
        locked = doc.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner"
        )
        doc.close()
        with self.assertRaises(PdfError) as ctx:
            extract_pdf(locked, "加密.pdf")
        self.assertIn("加密", str(ctx.exception))

    def test_clean_filename(self) -> None:
        self.assertEqual(clean_filename(r"..\..\etc\我的简历.PDF"), "我的简历.PDF")
        self.assertEqual(clean_filename("resume"), "resume.pdf")
        self.assertEqual(clean_filename(""), "resume.pdf")
        self.assertEqual(clean_filename('a<b>:c?.pdf'), "abc.pdf")

    def test_scanned_pdf_falls_back_to_ocr(self) -> None:
        seen: list[int] = []

        def fake_ocr(png: bytes) -> str:
            seen.append(len(png))
            return "贾文聪 求职意向 AI应用开发 实习经历 负责审核系统 性能提升"

        meta = extract_pdf(make_scanned_pdf(), "扫描件.pdf", ocr_func=fake_ocr)
        self.assertTrue(meta["ocr_used"])
        self.assertEqual(meta["ocr_pages"], 1)
        self.assertIn("求职意向", meta["text"])
        self.assertTrue(seen and seen[0] > 100)

    def test_scanned_pdf_ocr_too_short_raises(self) -> None:
        with self.assertRaises(PdfError) as ctx:
            extract_pdf(make_scanned_pdf(), "扫描件.pdf", ocr_func=lambda png: "   ")
        self.assertIn("未能", str(ctx.exception))


@unittest.skipIf(fitz is None, "未安装 PyMuPDF")
class ResumePdfApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.resume_db = d / "resumes.db"
        self.files_dir = d / "resume_files"
        self.app = create_app(
            db_path=d / "hub.db", resume_db_path=self.resume_db,
            export_dir=d / "exports", raw_dir=d / "raw",
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _upload_new(self, pdf: bytes, filename: str = "贾文聪-简历.pdf", **params):
        p = {"filename": filename, **params}
        return self.client.post(
            "/api/resumes/upload", params=p, content=pdf,
            headers={"Content-Type": "application/pdf"},
        )

    def _upload_version(self, rid: str, pdf: bytes, filename: str = "简历v2.pdf", **params):
        p = {"filename": filename, **params}
        return self.client.post(
            f"/api/resumes/{rid}/versions/pdf", params=p, content=pdf,
            headers={"Content-Type": "application/pdf"},
        )

    def test_upload_create_flow(self) -> None:
        pdf = make_pdf()
        res = self._upload_new(pdf)
        self.assertEqual(res.status_code, 201, res.text)
        data = res.json()
        resume = data["resume"]
        self.assertEqual(resume["title"], "贾文聪-简历")
        self.assertEqual(resume["current_version"], 1)
        ver = resume["versions"][0]
        self.assertTrue(ver["has_file"])
        self.assertEqual(ver["file_name"], "贾文聪-简历.pdf")
        self.assertEqual(ver["file_pages"], 1)
        self.assertEqual(ver["source"], "pdf")
        self.assertFalse(ver["ocr_used"])
        self.assertIn("实习经历", ver["content"])
        self.assertIn("Redis", ver["content"])
        ext = data["extracted"]
        self.assertEqual(ext["filename"], "贾文聪-简历.pdf")
        self.assertEqual(ext["pages"], 1)
        self.assertGreater(ext["chars"], 30)
        self.assertFalse(ext["ocr_used"])

        # 原件落盘并可按版本取回/下载
        rid = resume["id"]
        disk = list(self.files_dir.glob(f"{rid}_v1_*.pdf"))
        self.assertEqual(len(disk), 1)
        self.assertEqual(disk[0].read_bytes(), pdf)
        got = self.client.get(f"/api/resumes/{rid}/versions/1/file")
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.content, pdf)
        self.assertIn("application/pdf", got.headers["content-type"])
        self.assertTrue(got.headers["content-disposition"].startswith("inline"))
        dl = self.client.get(f"/api/resumes/{rid}/versions/1/file?download=1")
        self.assertTrue(dl.headers["content-disposition"].startswith("attachment"))
        # 列表里能看到当前版本带原件
        listed = self.client.get("/api/resumes").json()
        self.assertEqual(listed[0]["current_file_name"], "贾文聪-简历.pdf")
        # 上传的简历可直接走诊断
        diag = self.client.post("/api/diagnose", json={"resume_id": rid})
        self.assertEqual(diag.status_code, 200, diag.text)
        self.assertIn("score", diag.json())

    def test_title_override_and_scanned_ocr_flag(self) -> None:
        with mock.patch(
            "career_hub.resume_pdf._ocr_png_bytes",
            return_value="贾文聪 求职意向 AI 应用开发 实习经历 负责审核系统 性能提升 50%",
        ):
            res = self._upload_new(
                make_scanned_pdf(), filename="扫描版.pdf", title="春招主投版", target_role="AI 应用开发",
            )
        self.assertEqual(res.status_code, 201, res.text)
        data = res.json()
        self.assertEqual(data["resume"]["title"], "春招主投版")
        self.assertEqual(data["resume"]["target_role"], "AI 应用开发")
        self.assertTrue(data["resume"]["versions"][0]["ocr_used"])
        self.assertTrue(data["extracted"]["ocr_used"])
        self.assertIn("求职意向", data["resume"]["versions"][0]["content"])

    def test_upload_new_version_dedupe_and_rollback(self) -> None:
        pdf1 = make_pdf()
        rid = self._upload_new(pdf1).json()["resume"]["id"]
        pdf2 = make_pdf(SAMPLE + "\n新增项目：简历 PDF 版本管理，支持对比与回滚\n")

        res = self._upload_version(rid, pdf2, filename="简历-改.pdf", note="补一段项目")
        self.assertEqual(res.status_code, 201, res.text)
        data = res.json()
        self.assertEqual(data["resume"]["current_version"], 2)
        v2 = data["resume"]["versions"][0]
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["note"], "补一段项目")
        self.assertIn("版本管理", v2["content"])
        self.assertTrue(v2["has_file"])

        # 重复上传同一份 PDF → 409，不产生 v3
        dup = self._upload_version(rid, pdf2, filename="重复.pdf")
        self.assertEqual(dup.status_code, 409)
        self.assertIn("v2", dup.json()["detail"])
        self.assertEqual(self.client.get(f"/api/resumes/{rid}").json()["current_version"], 2)

        # v1 原件仍在，v2 可对比
        self.assertEqual(self.client.get(f"/api/resumes/{rid}/versions/1/file").content, pdf1)
        self.assertEqual(self.client.get(f"/api/resumes/{rid}/versions/2/file").content, pdf2)
        diff = self.client.get(f"/api/resumes/{rid}/compare?v1=1&v2=2").json()
        self.assertGreater(diff["added"], 0)

        # 回滚到 v1 → 生成 v3，内容与 PDF 原件都来自 v1
        rb = self.client.post(f"/api/resumes/{rid}/rollback", json={"version": 1})
        self.assertEqual(rb.status_code, 200, rb.text)
        r3 = rb.json()
        self.assertEqual(r3["current_version"], 3)
        v3 = r3["versions"][0]
        self.assertTrue(v3["has_file"])
        self.assertEqual(v3["note"], "回滚自 v1")
        self.assertEqual(self.client.get(f"/api/resumes/{rid}/versions/3/file").content, pdf1)
        # 历史版本一个不少
        self.assertEqual([v["version"] for v in r3["versions"]], [3, 2, 1])

    def test_missing_resume_and_invalid_pdf(self) -> None:
        r = self._upload_version("no-such-id", make_pdf())
        self.assertEqual(r.status_code, 404)
        bad = self._upload_new(b"hello world", filename="x.pdf")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("PDF", bad.json()["detail"])
        self.assertEqual(self.client.get("/api/resumes").json(), [])

    def test_text_versions_have_no_file(self) -> None:
        r = self.client.post("/api/resumes", json={
            "title": "手写简历", "content": "教育经历\n" + "项目经历\n" * 4,
        })
        self.assertEqual(r.status_code, 201, r.text)
        rid = r.json()["id"]
        res = self.client.post(f"/api/resumes/{rid}/versions/pdf", params={"filename": "补传.pdf"},
                               content=make_pdf(), headers={"Content-Type": "application/pdf"})
        self.assertEqual(res.status_code, 201, res.text)
        versions = {v["version"]: v for v in res.json()["resume"]["versions"]}
        self.assertFalse(versions[1]["has_file"])
        self.assertEqual(versions[1]["source"], "text")
        self.assertTrue(versions[2]["has_file"])
        self.assertEqual(self.client.get(f"/api/resumes/{rid}/versions/1/file").status_code, 404)

    def test_delete_resume_removes_files(self) -> None:
        pdf = make_pdf()
        rid = self._upload_new(pdf).json()["resume"]["id"]
        self.assertEqual(len(list(self.files_dir.glob("*.pdf"))), 1)
        r = self.client.delete(f"/api/resumes/{rid}")
        self.assertTrue(r.json()["deleted"])
        self.assertEqual(list(self.files_dir.glob("*.pdf")), [])


class ResumeStoreCompatTests(unittest.TestCase):
    def test_old_schema_migrates_without_losing_versions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            conn = sqlite3.connect(db)
            conn.executescript(
                """
                CREATE TABLE resumes (id TEXT PRIMARY KEY, title TEXT NOT NULL, target_role TEXT DEFAULT '',
                    current_version INTEGER DEFAULT 1, created_at TEXT, updated_at TEXT);
                CREATE TABLE resume_versions (id TEXT PRIMARY KEY, resume_id TEXT NOT NULL, version INTEGER NOT NULL,
                    content TEXT NOT NULL, note TEXT DEFAULT '', created_at TEXT, UNIQUE(resume_id, version));
                INSERT INTO resumes VALUES ('r1','旧简历','后端',1,'2026-01-01','2026-01-01');
                INSERT INTO resume_versions VALUES ('v1','r1',1,'旧正文内容','初始版本','2026-01-01');
                """
            )
            conn.commit()
            conn.close()
            store = ResumeStore(db)
            resume = store.get_resume("r1")
            self.assertEqual(len(resume["versions"]), 1)
            self.assertFalse(resume["versions"][0]["has_file"])
            self.assertEqual(resume["versions"][0]["source"], "text")
            self.assertEqual(resume["versions"][0]["content"], "旧正文内容")
            # 迁移后仍可追加新版本并比对
            r2 = store.save_version("r1", "旧正文内容\n新增一行", "改一版")
            self.assertEqual(r2["current_version"], 2)
            self.assertIsNotNone(store.compare("r1", 1, 2))
            # 旧版无原件
            self.assertIsNone(store.get_version_file("r1", 1))


if __name__ == "__main__":
    unittest.main()
