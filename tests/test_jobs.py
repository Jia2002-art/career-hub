"""职位推荐离线自测：解析、去重、屏蔽、半自动投递与 Web 接口。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.applications import ApplicationStore  # noqa: E402
from career_hub.jobs import (  # noqa: E402
    JobStore, fingerprint, norm_company, norm_position, parse_rows, read_source,
)
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_json_array_and_wrapped(self) -> None:
        rows = parse_rows(json.dumps([
            {"公司": "字节跳动", "岗位": "后端开发", "投递链接": "https://jobs.bytedance.com/a", "内推码": "BD1"},
            {"company": "腾讯", "position": "AI 应用开发"},
        ], ensure_ascii=False))
        self.assertEqual(rows[0]["company"], "字节跳动")
        self.assertEqual(rows[0]["url"], "https://jobs.bytedance.com/a")
        self.assertEqual(rows[0]["referral_code"], "BD1")
        self.assertEqual(rows[1]["company"], "腾讯")
        wrapped = parse_rows(json.dumps({"data": [{"company": "阿里", "position": "算法"}]}, ensure_ascii=False))
        self.assertEqual(wrapped[0]["company"], "阿里")

    def test_csv_tsv_markdown_and_html(self) -> None:
        csv_text = "公司,岗位,工作地点\n美团,后端开发,北京\n"
        self.assertEqual(parse_rows(csv_text)[0]["location"], "北京")
        tsv_text = "公司\t岗位\n拼多多\tAI 应用\n"
        self.assertEqual(parse_rows(tsv_text)[0]["company"], "拼多多")
        md = "| 公司 | 岗位 | 内推码 |\n|---|---|---|\n| 华为 | 软件开发 | HW26 |\n"
        self.assertEqual(parse_rows(md)[0]["referral_code"], "HW26")
        html = "<table><tr><th>公司</th><th>岗位</th></tr><tr><td>小米</td><td>前端</td></tr></table>"
        self.assertEqual(parse_rows(html)[0]["company"], "小米")

    def test_xlsx_with_shared_strings_and_hyperlinks(self) -> None:
        data = _build_xlsx([
            ["公司", "岗位", "招聘推文", "内推码"],
            ["字节跳动", "AI 应用开发", "2027 届校招正式批", "BD26"],
        ], hyperlink=("C2", "https://jobs.bytedance.com/campus/ai"))
        rows = parse_rows(data, "auto")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["company"], "字节跳动")
        self.assertEqual(rows[0]["position"], "AI 应用开发")
        self.assertEqual(rows[0]["referral_code"], "BD26")
        self.assertEqual(rows[0]["url"], "https://jobs.bytedance.com/campus/ai")

    def test_xlsx_url_column_hyperlink_overrides_text(self) -> None:
        data = _build_xlsx([
            ["公司", "岗位", "投递链接"],
            ["腾讯", "后端开发", "点击投递"],
        ], hyperlink=("C2", "https://join.qq.com/job/2"))
        rows = parse_rows(data, "xlsx")
        self.assertEqual(rows[0]["url"], "https://join.qq.com/job/2")

    def test_field_map_and_normalization(self) -> None:
        rows = parse_rows(json.dumps([{"企业名": "某厂", "职位名": "研发"}], ensure_ascii=False),
                          "json", {"company": "企业名", "position": "职位名"})
        self.assertEqual((rows[0]["company"], rows[0]["position"]), ("某厂", "研发"))
        self.assertEqual(norm_company("字节跳动（北京）有限公司"), "字节跳动")
        self.assertEqual(norm_position("AI 应用开发 (校招)"), "ai应用开发")
        self.assertEqual(fingerprint("A", "B", "https://x.com/1"), fingerprint("A", "B2", "https://x.com/1"))


class JobStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.resumes = ResumeStore(base / "resumes.db")
        self.apps = ApplicationStore(base / "resumes.db", resumes=self.resumes)
        self.jobs = JobStore(base / "jobs.db", applications=self.apps, resumes=self.resumes)
        self.csv_path = base / "source.csv"
        self.csv_path.write_text(
            "公司,岗位,链接,内推码,工作地点\n"
            "字节跳动,后端开发,https://jobs.bytedance.com/1,BD26,北京\n"
            "腾讯,AI 应用开发,https://join.qq.com/2,TX26,深圳\n"
            "美团,算法工程师,https://zhaopin.meituan.com/3,,北京\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fetch_source_dedup_and_latest_order(self) -> None:
        src = self.jobs.add_source({"name": "内推表", "url": str(self.csv_path)})
        r1 = self.jobs.fetch_source(src["id"])
        self.assertEqual((r1["status"], r1["added"], r1["invalid"]), ("ok", 3, 0))
        r2 = self.jobs.fetch_source(src["id"])
        self.assertEqual(r2["duplicate"], 3)
        self.assertEqual(r2["added"], 0)
        rec = self.jobs.recommendations()
        self.assertEqual(rec["total"], 3)
        self.assertEqual(rec["items"][0]["company"], "美团")  # 最新优先：最后导入的排前

    def test_dedup_against_applied_and_block(self) -> None:
        self.apps.create({"company": "字节跳动", "position": "后端开发", "applied_at": "2026-12-01"})
        src = self.jobs.add_source({"name": "表", "url": str(self.csv_path)})
        stats = self.jobs.fetch_source(src["id"])
        self.assertEqual(stats["added"], 2)  # 已投递的字节跳动被去重
        rec = self.jobs.recommendations()
        self.assertEqual(rec["stats"]["dedup_applied"], 1)
        self.assertEqual(rec["total"], 2)

        self.jobs.block_company("腾讯（深圳）", "不感兴趣")
        rec2 = self.jobs.recommendations()
        self.assertEqual(rec2["total"], 1)
        self.assertEqual(rec2["stats"]["blocked_companies"], 1)
        job = rec2["items"][0]
        self.assertEqual(job["company"], "美团")
        self.assertTrue(self.jobs.unblock_company(norm_company("腾讯")))
        self.assertEqual(self.jobs.recommendations()["total"], 2)

    def test_apply_assist_and_register_feeds_dedup(self) -> None:
        src = self.jobs.add_source({"name": "表", "url": str(self.csv_path)})
        self.jobs.fetch_source(src["id"])
        job = next(x for x in self.jobs.recommendations()["items"] if x["company"] == "腾讯")
        assist = self.jobs.apply_assist(job["id"])
        self.assertIn("TX26", assist["clipboard"])
        self.assertEqual(assist["url"], "https://join.qq.com/2")
        self.assertEqual(len(assist["checklist"]), 3)

        app = self.jobs.register_application(job["id"], {"channel": "内推"})
        self.assertEqual(app["company"], "腾讯")
        self.assertEqual(app["source"], "job_recommend")
        self.assertEqual(self.jobs.recommendations()["total"], 2)
        self.assertEqual(self.jobs.recommendations()["stats"]["dedup_applied"], 1)

    def test_fetch_xlsx_source(self) -> None:
        p = Path(self.tmp.name) / "export.xlsx"
        p.write_bytes(_build_xlsx([
            ["公司", "岗位", "投递链接", "内推码"],
            ["字节跳动", "AI 应用开发", "点击投递", "BD26"],
        ], hyperlink=("C2", "https://jobs.bytedance.com/ai")))
        src = self.jobs.add_source({"name": "腾讯文档导出", "url": str(p)})
        res = self.jobs.fetch_source(src["id"])
        self.assertEqual((res["status"], res["added"]), ("ok", 1))
        rec = self.jobs.recommendations()["items"][0]
        self.assertEqual(rec["url"], "https://jobs.bytedance.com/ai")
        self.assertEqual(rec["referral_code"], "BD26")

    def test_read_source_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            read_source("data/jobs/not_exist.csv")
        self.assertIn("字节跳动", read_source(str(self.csv_path)))

    def test_source_updated_at_order_and_backfill(self) -> None:
        rows = [
            {"company": "A公司", "position": "后端", "url": "https://a.com/1", "source_updated_at": "2026-10-01 10:00:00"},
            {"company": "B公司", "position": "前端", "url": "https://b.com/2", "source_updated_at": "2026-10-20 09:00:00"},
            {"company": "C公司", "position": "算法", "url": "https://c.com/3", "source_updated_at": "2026-10-10 12:00:00"},
        ]
        self.jobs.ingest_rows(rows, source_id="s1", source_name="表", discovered_at="2026-12-01T00:00:00")
        rec = self.jobs.recommendations()
        self.assertEqual([x["company"] for x in rec["items"]], ["B公司", "C公司", "A公司"])
        self.assertEqual(rec["items"][0]["source_updated_at"], "2026-10-20 09:00:00")
        # 已有库升级后再次同步：重复项回填表内更新时间
        self.jobs.ingest_rows([{**rows[2], "source_updated_at": "2026-10-25 08:00:00"}],
                              source_id="s1", source_name="表", discovered_at="2026-12-02T00:00:00")
        rec2 = self.jobs.recommendations()
        self.assertEqual(rec2["total"], 3)
        self.assertEqual(rec2["items"][0]["company"], "C公司")
        self.assertEqual(rec2["items"][0]["source_updated_at"], "2026-10-25 08:00:00")


class JobApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.csv_path = base / "jobs.csv"
        self.csv_path.write_text("公司,岗位,链接,内推码\n字节跳动,后端开发,https://a.com/1,BD26\n", encoding="utf-8")
        self.app = create_app(
            db_path=base / "posts.db", resume_db_path=base / "resumes.db",
            export_dir=base / "exports", raw_dir=base / "raw",
            chat_db_path=base / "chat.db", llm_config_path=base / "llm.json",
            jobs_db_path=base / "jobs.db",
        )
        from fastapi.testclient import TestClient
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_jobs_api_flow(self) -> None:
        src = self.client.post("/api/jobs/sources",
                               json={"name": "测试源", "url": str(self.csv_path)})
        self.assertEqual(src.status_code, 201)
        sid = src.json()["id"]
        fetched = self.client.post(f"/api/jobs/sources/{sid}/fetch")
        self.assertEqual(fetched.json()["added"], 1)
        recs = self.client.get("/api/jobs/recommendations").json()
        self.assertEqual(recs["total"], 1)
        jid = recs["items"][0]["id"]

        assist = self.client.get(f"/api/jobs/{jid}/apply-assist").json()
        self.assertIn("BD26", assist["clipboard"])
        blocked = self.client.post("/api/jobs/block", json={"company": "字节跳动"})
        self.assertEqual(blocked.status_code, 200)
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 0)
        self.assertEqual(len(self.client.get("/api/jobs/blocked").json()["items"]), 1)
        self.assertTrue(self.client.delete("/api/jobs/block/字节跳动").json()["deleted"])
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 1)

        reg = self.client.post(f"/api/jobs/{jid}/register", json={"channel": "内推"})
        self.assertEqual(reg.status_code, 200)
        self.assertEqual(reg.json()["application"]["company"], "字节跳动")
        self.assertEqual(self.client.get("/api/jobs/recommendations").json()["total"], 0)
        self.assertTrue(self.client.delete(f"/api/jobs/sources/{sid}").json()["deleted"])

    def test_open_job_in_builtin_browser(self) -> None:
        from career_hub.apply_browser import ApplyBrowser, BrowserUnavailable
        self.assertEqual(ApplyBrowser().status()["running"], False)

        src = self.client.post("/api/jobs/sources",
                               json={"name": "测试源", "url": str(self.csv_path)}).json()
        self.client.post(f"/api/jobs/sources/{src['id']}/fetch")
        jid = self.client.get("/api/jobs/recommendations").json()["items"][0]["id"]

        class FakeBrowser:
            def __init__(self) -> None:
                self.opened: list[tuple[str, str]] = []
                self.fail: Exception | None = None

            def open(self, url: str, job_id: str = "") -> dict:
                if self.fail:
                    raise self.fail
                self.opened.append((url, job_id))
                return {"url": url, "title": "招聘页", "pages": 1}

        fake = FakeBrowser()
        self.app.state.apply_browser = fake
        r = self.client.post(f"/api/jobs/{jid}/open-browser")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["title"], "招聘页")
        self.assertEqual(r.json()["job_id"], jid)
        self.assertEqual(fake.opened, [("https://a.com/1", jid)])

        fake.fail = BrowserUnavailable("pip install playwright")
        self.assertEqual(self.client.post(f"/api/jobs/{jid}/open-browser").status_code, 503)

        self.assertEqual(self.client.post("/api/jobs/not-exist/open-browser").status_code, 404)
        no_url = self.app.state.jobs.ingest_rows(
            [{"company": "无链接公司", "position": "岗位"}], source_id="s", source_name="表")
        self.assertEqual(no_url["added"], 1)
        bare = next(x for x in self.app.state.jobs.recommendations()["items"] if x["company"] == "无链接公司")
        self.assertEqual(self.client.post(f"/api/jobs/{bare['id']}/open-browser").status_code, 400)


def _build_xlsx(rows: list[list[str]], hyperlink: tuple[str, str] | None = None) -> bytes:
    """构造最小 XLSX（共享字符串 + 单元格超链接），供离线解析测试。"""
    from html import escape
    strings: list[str] = []
    index: dict[str, int] = {}

    def sid(value: str) -> int:
        if value not in index:
            index[value] = len(strings)
            strings.append(value)
        return index[value]

    sheet_rows = []
    for r, row in enumerate(rows, 1):
        cells = "".join(f'<c r="{chr(65 + c)}{r}" t="s"><v>{sid(str(v))}</v></c>'
                        for c, v in enumerate(row))
        sheet_rows.append(f'<row r="{r}">{cells}</row>')
    hl_xml = ""
    rels_xml = ""
    if hyperlink:
        ref, target = hyperlink
        hl_xml = f'<hyperlinks><hyperlink ref="{ref}" r:id="rId1"/></hyperlinks>'
        rels_xml = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
            f'Target="{escape(target, quote=True)}" TargetMode="External"/></Relationships>'
        )
    ss = ('<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
          + "".join(f"<si><t>{escape(s)}</t></si>" for s in strings) + "</sst>")
    sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
             f'<sheetData>{"".join(sheet_rows)}</sheetData>{hl_xml}</worksheet>')
    wb = ('<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
    wb_rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" '
               'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
               'Target="worksheets/sheet1.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/sharedStrings.xml", ss)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        if rels_xml:
            z.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels_xml)
    return buf.getvalue()


if __name__ == "__main__":
    unittest.main()
