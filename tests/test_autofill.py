"""一键填表自测：字段识别、选项匹配、资料存取、Web 接口与真实浏览器填表。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.apply_browser import (  # noqa: E402
    BrowserUnavailable, _PANEL_JS, ApplyBrowser, _to_date_value, _to_month_value, autofill_page,
)
from career_hub.autofill import (  # noqa: E402
    PROFILE_FIELDS, choose_option, guess_field, load_profile, normalize_profile,
    option_match_score, profile_ready, resolve_values, save_profile,
)
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class FieldGuessTests(unittest.TestCase):
    def test_common_labels(self) -> None:
        cases = [
            ("姓名", "name"), ("请输入真实姓名", "name"), ("名字", "name"),
            ("手机号码", "phone"), ("联系电话", "phone"), ("联系方式", "phone"),
            ("学校邮箱", "email"), ("电子邮箱", "email"), ("E-mail", "email"),
            ("毕业院校", "school"), ("就读学校", "school"),
            ("所学专业", "major"), ("专业名称", "major"),
            ("最高学历", "degree"), ("学位", "degree"),
            ("毕业时间", "graduation_year"), ("预计毕业时间", "graduation_year"),
            ("意向工作城市", "target_city"), ("期望工作地点", "target_city"),
            ("现居城市", "current_city"), ("当前所在地", "current_city"),
            ("应聘岗位", "target_position"), ("求职意向", "target_position"),
            ("内推码", "referral_code"), ("政治面貌", "political_status"),
            ("出生日期", "birthday"), ("到岗时间", "available_time"),
            ("个人主页", "github"),
        ]
        for label, want in cases:
            with self.subTest(label=label):
                self.assertEqual(guess_field(label), want)

    def test_negative_keywords_prevent_misfill(self) -> None:
        self.assertEqual(guess_field("紧急联系人电话", placeholder="请输入手机号"), "")
        self.assertEqual(guess_field("紧急联系人姓名"), "")
        self.assertEqual(guess_field("公司名称"), "")
        self.assertEqual(guess_field("学校名称", placeholder=""), "school")
        self.assertEqual(guess_field("验证码"), "")
        self.assertEqual(guess_field("是否接受调剂"), "")
        self.assertEqual(guess_field("专业技能"), "")
        self.assertEqual(guess_field("第一学历"), "")

    def test_placeholder_and_attributes(self) -> None:
        self.assertEqual(guess_field("", placeholder="请输入所学专业"), "major")
        self.assertEqual(guess_field("", placeholder="请填写11位手机号"), "phone")
        self.assertEqual(guess_field("", name="user_email"), "email")
        self.assertEqual(guess_field("", name="currentCity"), "current_city")
        self.assertEqual(guess_field("", autocomplete="tel"), "phone")
        self.assertEqual(guess_field("", autocomplete="bday"), "birthday")

    def test_custom_fields(self) -> None:
        keys = ("期望薪资", "是否接受调剂")
        self.assertEqual(guess_field("期望薪资", custom_keys=keys), "custom:期望薪资")
        self.assertEqual(guess_field("是否接受调剂", custom_keys=keys), "custom:是否接受调剂")
        self.assertEqual(guess_field("其他问题", custom_keys=keys), "")


class OptionMatchTests(unittest.TestCase):
    def test_degree_and_gender_aliases(self) -> None:
        self.assertGreaterEqual(option_match_score("硕士", "硕士研究生"), 80)
        self.assertGreaterEqual(option_match_score("硕士", "硕士"), 100)
        self.assertEqual(option_match_score("硕士", "本科"), 0)
        self.assertGreaterEqual(option_match_score("男", "男性"), 80)
        self.assertGreaterEqual(option_match_score("女", "female"), 80)

    def test_city_and_multi_values(self) -> None:
        self.assertGreaterEqual(option_match_score("上海", "上海市"), 80)
        self.assertEqual(option_match_score("上海", "北京"), 0)
        self.assertGreaterEqual(option_match_score("上海/杭州", "杭州市"), 80)

    def test_choose_option(self) -> None:
        opts = [
            {"value": "", "text": "请选择"},
            {"value": "1", "text": "本科"},
            {"value": "2", "text": "硕士研究生"},
        ]
        self.assertEqual(choose_option("硕士", opts)[0], 2)
        self.assertIsNone(choose_option("博士", opts))


class ProfileTests(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "autofill.json"
            self.assertFalse(profile_ready(load_profile(path)))
            saved = save_profile({
                "name": " 张三 ", "phone": "13800000000", "degree": "硕士",
                "custom_fields": {" 期望薪资 ": " 面议 ", "": "x"},
            }, path)
            self.assertEqual(saved["name"], "张三")
            self.assertEqual(saved["basic_extra_fields"], {"期望薪资": "面议"})
            self.assertEqual(saved["custom_fields"], {})
            loaded = load_profile(path)
            self.assertEqual(loaded["phone"], "13800000000")
            self.assertTrue(profile_ready(loaded))
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["degree"], "硕士")

    def test_resolve_values_job_defaults_and_placeholders(self) -> None:
        job = {"company": "某公司", "position": "AI 应用开发", "location": "苏州", "referral_code": "REF26"}
        vals = resolve_values({
            "name": "张三",
            "custom_fields": {"自我介绍": "应聘{company}的{position}", "意向地": "{city}"},
        }, job)
        self.assertEqual(vals["target_position"], "AI 应用开发")
        self.assertEqual(vals["referral_code"], "REF26")
        self.assertEqual(vals["target_city"], "苏州")
        self.assertEqual(vals["custom:自我介绍"], "应聘某公司的AI 应用开发")
        self.assertEqual(vals["custom:意向地"], "苏州")
        # 个人资料里显式填写的值优先于职位默认值
        vals2 = resolve_values({"target_position": "后端开发", "referral_code": "MINE"}, job)
        self.assertEqual(vals2["target_position"], "后端开发")
        self.assertEqual(vals2["referral_code"], "MINE")

    def test_normalize_profile_defaults(self) -> None:
        p = normalize_profile(None)
        expected = {f["key"] for f in PROFILE_FIELDS} | {
            "basic_extra_fields", "custom_fields", "custom_sections", "resume_id",
            "education", "experience", "projects", "awards", "certifications", "skills",
        }
        self.assertEqual(set(p.keys()), expected)
        self.assertEqual(p["basic_extra_fields"], {})
        self.assertEqual(p["custom_fields"], {})

    def test_date_helpers(self) -> None:
        self.assertEqual(_to_date_value("2027-06"), "2027-06-01")
        self.assertEqual(_to_date_value("2027/6/15"), "2027-06-15")
        self.assertEqual(_to_date_value("2027"), "2027-06-30")
        self.assertEqual(_to_month_value("2027-6"), "2027-06")
        self.assertEqual(_to_month_value("2027"), "2027-06")


class AutofillApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.profile_path = base / "autofill.json"
        self.csv_path = base / "jobs.csv"
        self.csv_path.write_text("公司,岗位,链接,内推码\n字节跳动,后端开发,https://a.com/1,BD26\n", encoding="utf-8")
        self.app = create_app(
            db_path=base / "posts.db", resume_db_path=base / "resumes.db",
            export_dir=base / "exports", raw_dir=base / "raw",
            chat_db_path=base / "chat.db", llm_config_path=base / "llm.json",
            jobs_db_path=base / "jobs.db", autofill_profile_path=self.profile_path,
        )
        from fastapi.testclient import TestClient
        self.client = TestClient(self.app)
        src = self.client.post("/api/jobs/sources",
                               json={"name": "测试源", "url": str(self.csv_path)}).json()
        self.client.post(f"/api/jobs/sources/{src['id']}/fetch")
        self.job = self.client.get("/api/jobs/recommendations").json()["items"][0]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_profile_endpoints(self) -> None:
        got = self.client.get("/api/jobs/autofill-profile").json()
        self.assertFalse(got["ready"])
        self.assertEqual(len(got["fields"]), len(PROFILE_FIELDS))
        self.assertEqual(got["profile"]["name"], "")

        saved = self.client.put("/api/jobs/autofill-profile", json={
            "name": "张三", "phone": "13800000000", "email": "zhang@example.com",
            "degree": "硕士",
            "basic_extra_fields": {"年龄": "24"},
            "custom_sections": [{"id": "sec-1", "title": "语言能力", "items": [{"id": "it-1", "title": "英语", "fields": {"精通程度": "日常会话"}}]}],
            "custom_fields": {"期望薪资": "面议"},
        })
        self.assertEqual(saved.status_code, 200)
        body = saved.json()
        self.assertTrue(body["ready"])
        self.assertEqual(body["profile"]["basic_extra_fields"].get("年龄"), "24")
        self.assertEqual(body["profile"]["basic_extra_fields"].get("期望薪资"), "面议")
        self.assertEqual(len(body["profile"]["custom_sections"]), 1)
        self.assertEqual(body["profile"]["custom_sections"][0]["title"], "语言能力")
        self.assertTrue(self.profile_path.is_file())

        # 不存在的简历 id 拒绝保存
        bad = self.client.put("/api/jobs/autofill-profile", json={"resume_id": "nope"})
        self.assertEqual(bad.status_code, 400)

        # 投递助手带上填表资料就绪标记
        assist = self.client.get(f"/api/jobs/{self.job['id']}/apply-assist").json()
        self.assertTrue(assist["autofill_ready"])

    def test_autofill_requires_profile_and_job(self) -> None:
        self.assertEqual(self.client.post("/api/jobs/not-exist/autofill").status_code, 404)
        not_ready = self.client.post(f"/api/jobs/{self.job['id']}/autofill")
        self.assertEqual(not_ready.status_code, 400)
        self.assertIn("填表资料", not_ready.json()["detail"])

    def test_autofill_api_passes_profile_job_and_resume_file(self) -> None:
        # 构造简历：v1 带 PDF 原件，v2 只有文字 → 应回退使用 v1 的 PDF
        resumes: ResumeStore = self.app.state.resumes
        res = resumes.create_resume(
            "后端简历", "教育背景\n苏州大学 计算机科学与技术\n技能 Python FastAPI",
            pdf={"data": b"%PDF-1.4 fake resume", "filename": "张三-简历.pdf", "pages": 1, "size": 21},
        )
        resumes.save_version(res["id"], "教育背景\n苏州大学 计算机科学与技术（更新）", note="文字修订")
        self.client.put("/api/jobs/autofill-profile", json={
            "name": "张三", "phone": "13800000000", "degree": "硕士",
            "resume_id": res["id"],
        })

        class FakeBrowser:
            def __init__(self) -> None:
                self.calls: list[dict] = []
                self.fail: Exception | None = None

            def autofill(self, job_id: str, **kwargs):
                if self.fail:
                    raise self.fail
                self.calls.append({"job_id": job_id, **kwargs})
                return {
                    "url": "https://a.com/1", "title": "招聘页", "entries": [
                        {"field": "name", "label": "姓名", "value": "张三", "status": "filled", "message": ""},
                    ], "manual": ["政治面貌"], "filled": 1, "failed": 0, "skipped": 1,
                    "resume_file": "张三-简历.pdf",
                }

        fake = FakeBrowser()
        self.app.state.apply_browser = fake
        r = self.client.post(f"/api/jobs/{self.job['id']}/autofill")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["company"], "字节跳动")
        self.assertEqual(body["position"], "后端开发")
        self.assertEqual(body["filled"], 1)
        self.assertEqual(body["manual"], ["政治面貌"])
        call = fake.calls[0]
        self.assertEqual(call["job_id"], self.job["id"])
        self.assertEqual(call["url"], "https://a.com/1")
        self.assertEqual(call["profile"]["name"], "张三")
        self.assertEqual(call["job"]["referral_code"], "BD26")
        self.assertTrue(Path(call["resume_file"]).is_file())
        self.assertTrue(call["resume_file"].endswith(".pdf"))

        fake.fail = BrowserUnavailable("pip install playwright")
        self.assertEqual(self.client.post(f"/api/jobs/{self.job['id']}/autofill").status_code, 503)
        fake.fail = RuntimeError("boom")
        self.assertEqual(self.client.post(f"/api/jobs/{self.job['id']}/autofill").status_code, 502)


def _launch_kwargs() -> dict | None:
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        return None
    from career_hub.apply_browser import _find_browser_executable
    exe = _find_browser_executable()
    return {"headless": True, "executable_path": exe} if exe else {"headless": True}


class PanelCallbackTests(unittest.TestCase):
    """页面浮窗回调（不启浏览器线程）：错误与忙态直接返回给浮窗展示。"""

    def test_error_and_busy_results(self) -> None:
        b = ApplyBrowser(profile_dir=Path(tempfile.mkdtemp()))
        b.set_autofill_context(lambda jid: (_ for _ in ()).throw(ValueError("请先在 Career Hub 的「填表资料」里填写并保存姓名、手机号或邮箱")))
        res = b._on_panel_autofill({"page": None})
        self.assertIn("填表资料", res["error"])
        b._filling = True
        self.assertEqual(b._on_panel_autofill({"page": None}), {"busy": True})
        b._filling = False
        # 未注册 provider 时给出可读错误，而不是抛异常
        b2 = ApplyBrowser(profile_dir=Path(tempfile.mkdtemp()))
        self.assertIn("未配置填表资料", b2._on_panel_autofill({"page": None})["error"])


def _panel_text(page) -> str:
    return page.evaluate("""() => {
      const h = document.getElementById('ch-af-host');
      return h && h.shadowRoot ? (h.shadowRoot.textContent || '') : '';
    }""")


def _wait_panel(page, needle: str, rounds: int = 80) -> str:
    text = ""
    for _ in range(rounds):
        page.wait_for_timeout(150)
        text = _panel_text(page)
        if needle in text:
            return text
    return text


class PanelBrowserTests(unittest.TestCase):
    """真实 headless 浏览器：页面内浮窗按钮 / Alt+Q 触发填表并把结果回显到浮窗。"""

    def _setup(self, html: str):
        kwargs = _launch_kwargs()
        if kwargs is None:
            self.skipTest("playwright 未安装")
        from playwright.sync_api import sync_playwright
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        pdf = base / "张三-简历.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        try:
            browser = pw.chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"无法启动浏览器：{exc}")
        self.addCleanup(browser.close)
        ctx = browser.new_context()
        b = ApplyBrowser(profile_dir=base / "profile")
        b.set_autofill_context(lambda jid: {
            "profile": {
                "name": "张三", "gender": "男", "phone": "13800000000",
                "email": "zhang@example.com", "school": "苏州大学",
                "major": "计算机科学与技术", "degree": "硕士", "target_city": "上海",
                "birthday": "2003-05",
            },
            "job": {"id": "t1", "company": "某公司", "position": "AI 应用开发", "referral_code": "REF26"},
            "resume_file": str(pdf),
        })
        ctx.expose_binding("__chAutofill", lambda source, *args: b._on_panel_autofill(source, *args))
        ctx.add_init_script(_PANEL_JS)
        page = ctx.new_page()
        page.goto(html)
        b._bind_page("t1", page)
        return b, page

    def test_pill_click_fills_and_reports(self) -> None:
        html = (ROOT / "tests" / "fixtures" / "autofill_form.html").resolve().as_uri()
        b, page = self._setup(html)
        text = _panel_text(page)
        self.assertIn("一键填表", text)
        self.assertIn("Alt+Q", text)

        # 点浮窗按钮（Shadow DOM 内）
        page.evaluate("""() => {
          const h = document.getElementById('ch-af-host');
          h.shadowRoot.querySelector('button').click();
        }""")
        text = _wait_panel(page, "已填")
        self.assertIn("已填", text)
        self.assertIn("需手动", text)
        self.assertIn("张三-简历.pdf", text)

        # 表单确实被填上
        self.assertEqual(page.locator("#xm").input_value(), "张三")
        self.assertEqual(page.locator('input[name="mobile"]').input_value(), "13800000000")
        self.assertEqual(page.locator('input[name="school"]').input_value(), "苏州大学")
        self.assertEqual(page.locator('select[name="degree"]').input_value(), "m")
        self.assertEqual(page.locator("#resume").evaluate("el => el.files.length"), 1)
        self.assertEqual(page.frame_locator("#inner").locator('input[name="referral"]').input_value(), "REF26")

    def test_keyboard_shortcut_triggers_fill(self) -> None:
        html = (ROOT / "tests" / "fixtures" / "autofill_form.html").resolve().as_uri()
        b, page = self._setup(html)
        page.keyboard.press("Alt+q")
        text = _wait_panel(page, "已填")
        self.assertIn("已填", text)
        self.assertEqual(page.locator("#xm").input_value(), "张三")

    def test_no_form_page_shows_hint(self) -> None:
        b, page = self._setup("data:text/html,<html><body><h1>职位列表</h1><p>暂无表单</p></body></html>")
        page.evaluate("""() => {
          const h = document.getElementById('ch-af-host');
          h.shadowRoot.querySelector('button').click();
        }""")
        text = _wait_panel(page, "没有发现可填写")
        self.assertIn("没有发现可填写的表单", text)


class ApplyBrowserPanelTests(unittest.TestCase):
    """ApplyBrowser 真实线程（headless）：打开页面即注入浮窗，并可通过 provider 完成填表。"""

    def test_open_injects_panel_and_autofill_uses_provider(self) -> None:
        kwargs = _launch_kwargs()
        if kwargs is None:
            self.skipTest("playwright 未安装")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        html = (ROOT / "tests" / "fixtures" / "autofill_form.html").resolve().as_uri()
        b = ApplyBrowser(profile_dir=base / "profile", headless=True)
        b.set_autofill_context(lambda jid: {
            "profile": {"name": "张三", "phone": "13800000000", "degree": "硕士", "target_city": "上海"},
            "job": {"id": jid, "company": "某公司", "position": "AI 应用开发", "referral_code": "REF26"},
            "resume_file": "",
        })
        try:
            try:
                info = b.open(html, job_id="t1")
            except BrowserUnavailable as exc:
                self.skipTest(f"无法启动浏览器：{exc}")
            self.assertIn("autofill_form", info["url"])
            # 等浮窗挂载（页面加载后 init script 会在 DOMContentLoaded 注入）
            status = {}
            for _ in range(30):
                status = b.status()
                if status.get("pages") and status["pages"][0].get("panel"):
                    break
                import time
                time.sleep(0.2)
            self.assertTrue(status.get("running"))
            self.assertTrue(status["pages"][0].get("panel"), status)

            report = b.autofill("t1", url=html)
            self.assertGreaterEqual(report["filled"], 4, report["entries"])
            self.assertEqual(report["failed"], 0, report["entries"])
            self.assertIn("name", [e["field"] for e in report["entries"]])
            self.assertEqual(report["company"], "某公司")
            self.assertGreater(report["controls"], 5)
        finally:
            b.close()


class AutofillBrowserTests(unittest.TestCase):
    def test_fill_local_form(self) -> None:
        kwargs = _launch_kwargs()
        if kwargs is None:
            self.skipTest("playwright 未安装")
        from playwright.sync_api import sync_playwright
        html = (ROOT / "tests" / "fixtures" / "autofill_form.html").resolve().as_uri()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pdf = Path(tmp.name) / "张三-简历.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        values = resolve_values({
            "name": "张三", "gender": "男", "phone": "13800000000",
            "email": "zhang@example.com", "school": "苏州大学",
            "major": "计算机科学与技术", "degree": "硕士", "target_city": "上海",
            "referral_code": "REF26", "birthday": "2003-05",
        }, {"position": "AI 应用开发"})
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(**kwargs)
            except Exception as exc:  # noqa: BLE001
                self.skipTest(f"无法启动浏览器：{exc}")
            try:
                page = browser.new_page()
                page.goto(html)
                report = autofill_page(page, values, resume_file=str(pdf))

                self.assertEqual(page.locator("#xm").input_value(), "张三")
                self.assertEqual(page.locator('input[name="mobile"]').input_value(), "13800000000")
                self.assertEqual(page.locator('input[name="email"]').input_value(), "zhang@example.com")
                self.assertEqual(page.locator('input[name="school"]').input_value(), "苏州大学")
                self.assertEqual(page.locator('input[name="major_x"]').input_value(), "计算机科学与技术")
                self.assertEqual(page.locator('select[name="degree"]').input_value(), "m")
                self.assertTrue(page.locator('input[name="gender"][value="male"]').is_checked())
                self.assertEqual(
                    page.locator("#citySelect .ant-select-selection-item").inner_text().strip(), "上海",
                )
                self.assertEqual(page.locator("#resume").evaluate("el => el.files.length"), 1)
                # 未匹配 / 只读 / 协议勾选不被自动填写
                self.assertEqual(page.locator('input[name="emg_phone"]').input_value(), "")
                self.assertEqual(page.locator('input[name="birthday"]').input_value(), "")
                self.assertFalse(page.locator('input[name="agree"]').is_checked())
                # iframe 内表单也被填写
                inner = page.frame_locator("#inner")
                self.assertEqual(inner.locator('input[name="referral"]').input_value(), "REF26")

                self.assertEqual(report["failed"], 0, report["entries"])
                self.assertGreaterEqual(report["filled"], 10)
                self.assertEqual(report["resume_file"], "张三-简历.pdf")
                self.assertIn("紧急联系人电话", report["manual"])
                self.assertIn("出生年月", report["manual"])
                # 临时标记已清理
                self.assertEqual(page.locator("[data-ch-af]").count(), 0)
            finally:
                browser.close()

    def test_skips_unloaded_iframe(self) -> None:
        """加载不出来的第三方 iframe 没有执行上下文，不能把填表卡死。"""
        kwargs = _launch_kwargs()
        if kwargs is None:
            self.skipTest("playwright 未安装")
        import time
        from playwright.sync_api import sync_playwright
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        page_path = Path(tmp.name) / "with_hung_frame.html"
        page_path.write_text(
            "<!doctype html><html><body>"
            "<label for='xm'>姓名</label><input id='xm' placeholder='姓名'>"
            "<iframe src='http://10.255.255.1:81/never'></iframe>"
            "</body></html>",
            encoding="utf-8",
        )
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(**kwargs)
            except Exception as exc:  # noqa: BLE001
                self.skipTest(f"无法启动浏览器：{exc}")
            try:
                page = browser.new_page()
                page.goto(page_path.as_uri(), wait_until="domcontentloaded", timeout=15000)
                page.wait_for_timeout(500)
                started = time.monotonic()
                report = autofill_page(page, {"name": "张三"})
                elapsed = time.monotonic() - started
                self.assertEqual(page.locator("#xm").input_value(), "张三")
                self.assertEqual(report["failed"], 0, report["entries"])
                self.assertLess(elapsed, 15.0, f"填表耗时过长：{elapsed:.1f}s")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
