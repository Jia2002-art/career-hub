"""腾讯文档自动同步离线自测：公开数据块解码、字段还原与入库去重。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub import docs_sync  # noqa: E402
from career_hub.applications import ApplicationStore  # noqa: E402
from career_hub.jobs import JobStore  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


def _resp(block: object) -> dict:
    return {"retcode": 0, "data": {"initialAttributedText": {
        "text": [{"smartsheet": docs_sync.encode_sheet_block(block)}],
    }}}


HEAD_BLOCK = [[{"c": {"k3": {"k3": {
    "fCompany": {"k30": "企业名称"},
    "fLink": {"k30": "内推链接"},
    "fText": {"k30": "整体文案"},
    "fCode": {"k30": "内推码(区分大小写)"},
    "fType": {"k30": "招聘类型", "k9": {"k3": [{"k1": "o1", "k2": "秋招"}]}},
    "fUpdate": {"k30": "更新时间"},
}}}}]]

DATA_BLOCK = [[{"c": {"k2": {"k1": {"r1": {"k1": {
    "fCompany": {"k1": [{"k1": "text", "k2": "示例科技"}]},
    "fLink": {"k8": [{"k1": "url", "k3": "https://example.com/campus/1"}]},
    "fText": {"k1": [{"k1": "text", "k2": "#2027 届校招正式启动\nAI 应用开发"}]},
    "fCode": {"k1": [{"k1": "text", "k2": "CODE1"}]},
    "fType": {"k9": ["o1"]},
    "fUpdate": {"k4": "1791988314811", "k30": 4},
}}}}}}]]


class DocsDecodeTests(unittest.TestCase):
    def test_decode_extract_and_normalize(self) -> None:
        head = docs_sync.decode_sheet_block(_resp(HEAD_BLOCK))
        data = docs_sync.decode_sheet_block(_resp(DATA_BLOCK))
        fields, options = docs_sync.extract_fields_and_options(head)
        self.assertEqual(fields["fCompany"], "企业名称")
        self.assertEqual(options["o1"], "秋招")
        rows = docs_sync.extract_rows(data, fields, options)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["整体文案"], "#2027 届校招正式启动\nAI 应用开发")
        self.assertEqual(rows[0]["更新时间"], "2026-10-14 22:31:54")
        norm = docs_sync.normalize_docs_rows(rows)
        self.assertEqual(norm[0]["company"], "示例科技")
        self.assertEqual(norm[0]["url"], "https://example.com/campus/1")
        self.assertEqual(norm[0]["referral_code"], "CODE1")
        self.assertEqual(norm[0]["job_type"], "秋招")
        self.assertEqual(norm[0]["position"], "2027 届校招正式启动")
        self.assertEqual(norm[0]["source_updated_at"], "2026-10-14 22:31:54")

    def test_section_note_row_is_filtered(self) -> None:
        head = docs_sync.decode_sheet_block(_resp(HEAD_BLOCK))
        fields, options = docs_sync.extract_fields_and_options(head)
        note_block = [[{"c": {"k2": {"k1": {"r9": {"k1": {
            "fCompany": {"k1": [{"k1": "text", "k2": "必投的重点企业（HC更多）"}]},
            "fText": {"k1": [{"k1": "text", "k2": "往下滑还有硬件类、文科类内推"}]},
        }}}}}}]]
        rows = docs_sync.extract_rows(docs_sync.decode_sheet_block(_resp(note_block)), fields, options)
        self.assertEqual(docs_sync.normalize_docs_rows(rows), [])

    def test_bad_response_raises(self) -> None:
        with self.assertRaises(docs_sync.DocsSyncError):
            docs_sync.decode_sheet_block({"retcode": 200047, "errmsg": "RightInfo is empty"})

    def test_non_docs_url_raises(self) -> None:
        with self.assertRaises(docs_sync.DocsSyncError):
            docs_sync.sync_docs("https://example.com/not-docs")


class DocsSyncApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.resumes = ResumeStore(base / "resumes.db")
        self.apps = ApplicationStore(base / "resumes.db", resumes=self.resumes)
        self.jobs = JobStore(base / "jobs.db", applications=self.apps, resumes=self.resumes)
        self.app = create_app(
            db_path=base / "posts.db", resume_db_path=base / "resumes.db",
            export_dir=base / "exports", raw_dir=base / "raw",
            chat_db_path=base / "chat.db", llm_config_path=base / "llm.json",
            jobs_db_path=base / "jobs.db",
        )
        from fastapi.testclient import TestClient
        self.client = TestClient(self.app)
        self.rows = docs_sync.normalize_docs_rows(docs_sync.extract_rows(
            docs_sync.decode_sheet_block(_resp(DATA_BLOCK)), *docs_sync.extract_fields_and_options(
                docs_sync.decode_sheet_block(_resp(HEAD_BLOCK)))))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sync_endpoint_ingests_and_dedups(self) -> None:
        original = docs_sync.sync_docs
        docs_sync.sync_docs = lambda url: self.rows  # type: ignore[assignment]
        try:
            r1 = self.client.post("/api/jobs/sync", json={"url": "https://docs.qq.com/smartsheet/ABC"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.json()["added"], 1)
            recs = self.client.get("/api/jobs/recommendations").json()
            self.assertEqual(recs["total"], 1)
            self.assertEqual(recs["items"][0]["url"], "https://example.com/campus/1")
            r2 = self.client.post("/api/jobs/sync", json={"url": "https://docs.qq.com/smartsheet/ABC"})
            self.assertEqual(r2.json()["added"], 0)
            self.assertEqual(r2.json()["duplicate"], 1)
            self.assertEqual(len(self.client.get("/api/jobs/sources").json()["items"]), 1)
        finally:
            docs_sync.sync_docs = original  # type: ignore[assignment]

    def test_sync_endpoint_503_when_playwright_missing(self) -> None:
        original = docs_sync.sync_docs
        def unavailable(url: str) -> list[dict[str, str]]:
            raise docs_sync.BrowserSyncUnavailable("pip install playwright")
        docs_sync.sync_docs = unavailable  # type: ignore[assignment]
        try:
            r = self.client.post("/api/jobs/sync", json={"url": "https://docs.qq.com/smartsheet/ABC"})
            self.assertEqual(r.status_code, 503)
        finally:
            docs_sync.sync_docs = original  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
