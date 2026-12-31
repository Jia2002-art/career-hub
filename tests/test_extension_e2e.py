"""浏览器扩展 content.js 端到端实测（Playwright + Edge 真实 DOM）。

覆盖场景：
1. 腾讯文档收集表（之江实验室 DOM 结构）：姓名/性别单选/手机号/邮箱/拟毕业院校/专业/最高学历单选/拟毕业时间日期弹窗/简历附件上传
2. 北森 iTalent 表单：多段教育经历、多段项目经历（仅第 3 段项目名称为空时的「补充空项」不错位）、顶部「重新上传」不重复上传简历、回存字段三级父子归属
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CONTENT_JS = ROOT / "extension" / "dist" / "content.js"

MOCK_PROFILE = {
    "personal": {
        "name": "贾文聪",
        "gender": "男",
        "birthDate": "2002-02",
        "phone": "13800000000",
        "email": "demo@example.com",
        "currentAddress": "苏州",
        "hometown": "河南商丘",
    },
    "education": [
        {
            "id": "edu-1",
            "school": "苏州大学",
            "college": "计算机科学与技术学院",
            "educationType": "统招全日制",
            "major": "软件工程",
            "degree": "硕士",
            "startDate": "2024-09",
            "endDate": "2027-06",
            "gpa": "3.61/4",
            "ranking": "前30%",
        },
        {
            "id": "edu-2",
            "school": "河南工业大学",
            "college": "人工智能与大数据学院",
            "educationType": "统招全日制",
            "major": "软件工程",
            "degree": "本科",
            "startDate": "2020-09",
            "endDate": "2024-06",
            "gpa": "3.82/5",
            "ranking": "前10%",
        },
    ],
    "experience": [
        {
            "id": "exp-1",
            "company": "广东锐博软件科技有限公司",
            "position": "AI应用开发实习生",
            "startDate": "2026-04",
            "endDate": "2026-08",
            "description": "参与智能助手与工作流开发",
        }
    ],
    "projects": [
        {
            "id": "proj-1",
            "name": "报名材料智能审核系统",
            "role": "核心开发",
            "startDate": "2026-04",
            "endDate": "2026-06",
            "description": "审核系统描述",
        },
        {
            "id": "proj-2",
            "name": "企业级EHR Agentic AI业务自动化",
            "role": "AI应用开发实习生",
            "startDate": "2026-06",
            "endDate": "2026-08",
            "description": "EHR系统描述",
        },
        {
            "id": "proj-3",
            "name": "求职本地工作台 Career Hub",
            "role": "独立开发",
            "startDate": "2026-12",
            "endDate": "至今",
            "description": "本地求职工作台",
        },
    ],
    "awards": [
        {
            "id": "award-1",
            "name": "苏州大学研究生学业奖学金一等奖",
            "role": "院校级",
            "date": "2025-10",
            "description": "",
        }
    ],
    "skills": ["Java", "Python"],
    "customInformation": [],
    "certifications": [],
    "resume": {
        "fileName": "CV-backend.pdf",
        "fileData": "data:application/pdf;base64,JVBERi0xLjQK",
        "fileType": "application/pdf",
        "fileSize": 10,
        "uploadedAt": "2026-12-30T00:00:00Z",
    },
}

CHROME_SHIM = """
window.__msgListeners = [];
window.chrome = {
  runtime: {
    onMessage: {
      addListener(fn) { window.__msgListeners.push(fn); }
    },
    async sendMessage(msg) {
      if (msg.type === 'GET_USER_PROFILE') {
        return { success: true, data: window.__MOCK_PROFILE };
      }
      return { success: true, data: {} };
    }
  }
};
window.__dispatchExtMsg = (msg) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('timeout waiting for ext msg response')), 6000);
  for (const fn of window.__msgListeners) {
    fn(msg, {}, (resp) => { clearTimeout(timer); resolve(resp); });
  }
});
"""

QQ_FORM_HTML = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
<div class="question" data-type="simple"><div class="question-main"><div class="question-main-index">01 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">姓名</span></div>
  <div class="question-content"><div class="form-simple"><textarea placeholder="请输入"></textarea></div></div></div></div></div>

<div class="question" data-type="radio"><div class="question-main"><div class="question-main-index">02 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">性别</span></div>
  <div class="question-content"><div class="form-choice form-choice-radio">
    <div role="radio" aria-checked="false" class="form-choice-option form-choice-radio-option" onclick="this.setAttribute('aria-checked','true');this.classList.add('checked')">男</div>
    <div role="radio" aria-checked="false" class="form-choice-option form-choice-radio-option" onclick="this.setAttribute('aria-checked','true');this.classList.add('checked')">女</div>
  </div></div></div></div></div>

<div class="question" data-type="simple"><div class="question-main"><div class="question-main-index">03 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">手机号</span></div>
  <div class="question-content"><div class="form-simple"><textarea placeholder="请输入"></textarea></div></div></div></div></div>

<div class="question" data-type="simple"><div class="question-main"><div class="question-main-index">04 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">邮箱</span></div>
  <div class="question-content"><div class="form-simple"><textarea placeholder="请输入"></textarea></div></div></div></div></div>

<div class="question" data-type="simple"><div class="question-main"><div class="question-main-index">05 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">拟毕业院校</span></div>
  <div class="question-content"><div class="form-simple"><textarea placeholder="请输入"></textarea></div></div></div></div></div>

<div class="question" data-type="simple"><div class="question-main"><div class="question-main-index">06 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">专业/研究方向</span></div>
  <div class="question-content"><div class="form-simple"><textarea placeholder="请输入"></textarea></div></div></div></div></div>

<div class="question" data-type="radio"><div class="question-main"><div class="question-main-index">07 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">最高学历</span></div>
  <div class="question-content"><div class="form-choice form-choice-radio">
    <div role="radio" aria-checked="false" class="form-choice-option form-choice-radio-option" onclick="this.setAttribute('aria-checked','true');this.classList.add('checked')">本科</div>
    <div role="radio" aria-checked="false" class="form-choice-option form-choice-radio-option" onclick="this.setAttribute('aria-checked','true');this.classList.add('checked')">硕士</div>
    <div role="radio" aria-checked="false" class="form-choice-option form-choice-radio-option" onclick="this.setAttribute('aria-checked','true');this.classList.add('checked')">博士及以上</div>
  </div></div></div></div></div>

<div class="question" data-type="date"><div class="question-main"><div class="question-main-index">08 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">拟毕业时间</span></div>
  <div class="question-content"><div class="form-date">
    <div id="q8-date" class="form-date-main" style="width:240px;height:34px;border:1px solid #ccc;" onclick="openDatePopup()">
      <div id="q8-text" class="form-ui-component-basic-text">年/月</div>
    </div>
  </div></div></div></div></div>

<div class="question" data-type="file"><div class="question-main"><div class="question-main-index">09 *</div>
  <div class="question-main-content"><div class="question-title"><span class="form-auto-ellipsis">简历附件</span></div>
  <div class="question-content"><input id="q9-file" type="file" /></div></div></div></div>

<div id="date-popup" class="picker-panel" style="display:none;position:fixed;left:40px;top:40px;width:240px;height:200px;background:#fff;border:1px solid #999;">
  <div class="picker-header">
    <button class="prev-year" onclick="chgYear(-1)">«</button>
    <span id="pop-year">2026</span>年
    <button class="next-year" onclick="chgYear(1)">»</button>
  </div>
  <div style="display:grid;grid-template-columns:repeat(3,1fr);">
    <button onclick="pickMonth(1)">1月</button><button onclick="pickMonth(2)">2月</button><button onclick="pickMonth(3)">3月</button>
    <button onclick="pickMonth(4)">4月</button><button onclick="pickMonth(5)">5月</button><button onclick="pickMonth(6)">6月</button>
  </div>
</div>
<script>
  window.__popYear = 2026;
  function openDatePopup() { document.getElementById('date-popup').style.display = 'block'; }
  function chgYear(d) { window.__popYear += d; document.getElementById('pop-year').textContent = String(window.__popYear); }
  function pickMonth(m) {
    document.getElementById('q8-text').textContent = window.__popYear + '-' + String(m).padStart(2, '0');
    document.getElementById('date-popup').style.display = 'none';
  }
</script>
</body></html>"""

BEISEN_HTML = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
<header style="display:flex;gap:12px;">
  <div><span>CV-backend.pdf</span> <label>重新上传<input id="top-resume" type="file" /></label></div>
</header>
<h2>项目经历</h2>
<div class="proj-card">
  <div class="row"><div><span>*</span><span>项目名称</span></div><div><input id="p1-name" value="报名材料智能审核系统" /></div></div>
  <div class="row"><div><span>职务</span></div><div><input id="p1-role" value="AI应用开发实习生" /></div></div>
</div>
<div class="proj-card">
  <div class="row"><div><span>*</span><span>项目名称</span></div><div><input id="p2-name" value="企业级EHR Agentic AI业务自动化" /></div></div>
  <div class="row"><div><span>职务</span></div><div><input id="p2-role" value="AI应用开发实习生" /></div></div>
</div>
<div class="proj-card">
  <div class="row"><div><span>*</span><span>项目名称</span></div><div><input id="p3-name" placeholder="请输入" value="" /></div></div>
  <div class="row"><div><span>职务</span></div><div><input id="p3-role" value="技术栈" /></div></div>
</div>
</body></html>"""


class ExtensionE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True, channel="msedge")
        cls.content_js = CONTENT_JS.read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.browser.close()
        cls.pw.stop()

    def _load_page(self, html: str):
        page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_content(html)
        page.evaluate(f"window.__MOCK_PROFILE = {json.dumps(MOCK_PROFILE, ensure_ascii=False)};")
        page.add_script_tag(content=CHROME_SHIM)
        page.add_script_tag(content=self.content_js)
        page.wait_for_timeout(200)
        return page

    def test_qq_docs_form_fill_all_9_fields(self) -> None:
        page = self._load_page(QQ_FORM_HTML)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                tas: Array.from(document.querySelectorAll('textarea')).map(t => t.value),
                gender: document.querySelectorAll('.form-choice-radio')[0].querySelector('[aria-checked="true"]')?.textContent?.trim() || '',
                degree: document.querySelectorAll('.form-choice-radio')[1].querySelector('[aria-checked="true"]')?.textContent?.trim() || '',
                gradDate: document.getElementById('q8-text').textContent.trim(),
                fileCount: document.getElementById('q9-file').files.length,
            })""")
            self.assertEqual(vals["tas"][0], "贾文聪")
            self.assertEqual(vals["gender"], "男")
            self.assertEqual(vals["tas"][1], "13800000000")
            self.assertEqual(vals["tas"][2], "demo@example.com")
            self.assertEqual(vals["tas"][3], "苏州大学")
            self.assertEqual(vals["tas"][4], "软件工程")
            self.assertEqual(vals["degree"], "硕士")
            self.assertEqual(vals["gradDate"], "2027-06")
            # 快速填充不自动上传简历，避免触发站点解析覆盖刚填好的字段
            self.assertEqual(vals["fileCount"], 0)
            # 单独触发「上传简历」按钮才会上传 PDF
            up = page.evaluate("() => window.__dispatchExtMsg({ type: 'UPLOAD_RESUME_ONLY' })")
            self.assertTrue(up["success"], up)
            self.assertEqual(up["data"]["uploadedCount"], 1)
            self.assertEqual(page.evaluate("() => document.getElementById('q9-file').files.length"), 1)
            # 触发「清空表单」清空所有文本框与已上传附件
            clr = page.evaluate("() => window.__dispatchExtMsg({ type: 'CLEAR_FORM' })")
            self.assertTrue(clr["success"], clr)
            self.assertGreaterEqual(clr["data"]["clearedCount"], 6)
            self.assertEqual(
                page.evaluate("() => Array.from(document.querySelectorAll('textarea')).map(t => t.value)"),
                ["", "", "", "", ""],
            )
            self.assertEqual(page.evaluate("() => document.getElementById('q9-file').files.length"), 0)
        finally:
            page.close()

    def test_beisen_only_empty_fills_third_project_and_skips_reupload(self) -> None:
        page = self._load_page(BEISEN_HTML)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: true } })")
            self.assertTrue(resp["success"], resp)
            self.assertEqual(resp["data"]["uploadedCount"], 0)
            vals = page.evaluate("""() => ({
                p1: document.getElementById('p1-name').value,
                p2: document.getElementById('p2-name').value,
                p3: document.getElementById('p3-name').value,
                p3Role: document.getElementById('p3-role').value,
                topFiles: document.getElementById('top-resume').files.length,
            })""")
            self.assertEqual(vals["p1"], "报名材料智能审核系统")
            self.assertEqual(vals["p2"], "企业级EHR Agentic AI业务自动化")
            self.assertEqual(vals["p3"], "求职本地工作台 Career Hub")
            self.assertEqual(vals["p3Role"], "技术栈")
            self.assertEqual(vals["topFiles"], 0)
        finally:
            page.close()

    def test_feishu_harvest_ignores_hint_text_and_clear_clicks_clear_icon(self) -> None:
        feishu_html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <h2>教育经历</h2>
        <div class="ud-formily-item">
          <div class="ud-formily-item-label"><label>学校 *</label></div>
          <div><input id="fs-school" value="苏州大学" style="border:1px solid #ccc;" /></div>
        </div>
        <div class="ud-formily-item">
          <div class="ud-formily-item-label"><label>学历 *</label></div>
          <div class="ud__select" style="border:1px solid #ccc;height:34px;display:flex;align-items:center;">
            <span id="fs-deg-val" class="ud__select__selector__selectItem">硕士</span>
            <span id="fs-deg-clear" class="ud__select__clear" style="display:none;width:16px;height:16px;" onclick="document.getElementById('fs-deg-val').textContent=''"><svg width="14" height="14"></svg></span>
          </div>
        </div>
        <div class="ud-formily-item">
          <div class="ud-formily-item-label"><label>家乡 *</label></div>
          <div id="fs-home-box" class="hashed-select-xyz" style="border:1px solid #ccc;height:34px;width:240px;display:flex;align-items:center;justify-content:space-between;" onmouseenter="setTimeout(() => { if (!this.querySelector('.h-clr')) { const s = document.createElement('span'); s.className='h-clr'; s.style.cssText='width:18px;height:18px;display:inline-block;'; s.innerHTML='<svg width=14 height=14></svg>'; s.onclick = () => { document.getElementById('fs-home-inp').value=''; s.remove(); }; this.appendChild(s); } }, 10)">
            <input id="fs-home-inp" readonly placeholder="请选择" value="中国大陆" />
          </div>
        </div>
        <div class="ud-formily-item">
          <div class="ud-formily-item-label"><label>起止时间 *</label></div>
          <div style="color:#999;font-size:12px;">无准确的毕业时间可填写预计毕业时间</div>
          <div style="border:1px solid #ccc;"><input value="2024-09" /></div>
        </div>
        </body></html>"""
        page = self._load_page(feishu_html)
        try:
            harv = page.evaluate("() => window.__dispatchExtMsg({ type: 'HARVEST_FILLED_FIELDS' })")
            self.assertTrue(harv["success"], harv)
            values = [f["value"] for f in harv["data"]["fields"]]
            self.assertNotIn("无准确的毕业时间可填写预计毕业时间", values)

            clr = page.evaluate("() => window.__dispatchExtMsg({ type: 'CLEAR_FORM' })")
            self.assertTrue(clr["success"], clr)
            self.assertEqual(page.evaluate("() => document.getElementById('fs-school').value"), "")
            self.assertEqual(page.evaluate("() => document.getElementById('fs-deg-val').textContent"), "")
            self.assertEqual(page.evaluate("() => document.getElementById('fs-home-inp').value"), "")
        finally:
            page.close()

    def test_card_level_binding_and_mutation_diff_dropdown_no_misalignment(self) -> None:
        """验证整卡绑定 + DOM 变化差分下拉选择（不依赖任何 UI 库类名），彻底杜绝跨段错位。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <h2>教育经历</h2>
        <div class="edu-block">
          <div><span>学校 *</span><div><input id="e1-school" value="" /></div></div>
          <div><span>学历 *</span><div><input id="e1-deg" readonly placeholder="请选择" value="本科" onclick="openCustomPop(this)" /></div></div>
          <div><span>开始时间</span><div><input id="e1-start" value="2020-09" /></div></div>
          <div><span>结束时间</span><div><input id="e1-end" value="2024-06" /></div></div>
        </div>
        <div class="edu-block">
          <div><span>学校 *</span><div><input id="e2-school" value="" /></div></div>
          <div><span>学历 *</span><div><input id="e2-deg" readonly placeholder="请选择" value="硕士" onclick="openCustomPop(this)" /></div></div>
          <div><span>开始时间</span><div><input id="e2-start" value="2024-09" /></div></div>
          <div><span>结束时间</span><div><input id="e2-end" value="2027-06" /></div></div>
        </div>
        <script>
          function openCustomPop(targetInput) {
            document.querySelectorAll('.hashed-pop-xyz').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'hashed-pop-xyz';
            pop.style.cssText = 'position:fixed;left:40px;top:40px;width:160px;height:120px;background:#fff;border:1px solid #ccc;';
            for (const opt of ['本科', '硕士', '博士']) {
              const row = document.createElement('div');
              row.style.cssText = 'height:28px;cursor:pointer;';
              row.textContent = opt;
              row.onclick = () => { targetInput.value = opt; pop.remove(); };
              pop.appendChild(row);
            }
            document.body.appendChild(pop);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                e1: [document.getElementById('e1-school').value, document.getElementById('e1-deg').value, document.getElementById('e1-start').value, document.getElementById('e1-end').value],
                e2: [document.getElementById('e2-school').value, document.getElementById('e2-deg').value, document.getElementById('e2-start').value, document.getElementById('e2-end').value],
            })""")
            self.assertEqual(vals["e1"], ["苏州大学", "硕士", "2024-09", "2027-06"])
            self.assertEqual(vals["e2"], ["河南工业大学", "本科", "2020-09", "2024-06"])
        finally:
            page.close()

    def test_real_feishu_atsx_allow_clear_clicks_clear_button_not_wrapper(self) -> None:
        """使用飞书真实 outerHTML 验证 onClick / onMouseDown 两种清除按钮均可清空且不点开下拉框，且 YYYY-MM 识别为空。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <h2>基础信息</h2>
        <div class="atsx-col atsx-form-item-control-wrapper"><div class="atsx-form-item-control has-success"><span class="atsx-form-item-children">
          <div id="current_city_code" class="atsx-select-lg atsx-select-theme-default atsx-select atsx-select-enabled atsx-select-allow-clear" style="width:280px;height:40px;border:1px solid #ccc;" onclick="window.__openedDropdown = true">
            <div class="atsx-select-selection atsx-select-selection--single" role="combobox" aria-expanded="false" tabindex="0">
              <div class="atsx-select-selection__rendered" data-cy="contentRender">
                <div data-cy="selectedValue" class="atsx-select-selection-selected-value"><span id="city-val" data-cy-value="中国大陆">中国大陆</span></div>
                <div data-cy="searchInline" class="atsx-select-search atsx-select-search--inline" style="display:none;"><input id="current_city_code" class="atsx-select-search__field" value="" /></div>
              </div>
              <span class="atsx-select-selection__clear" unselectable="on" data-cy="clear" onclick="event.stopPropagation(); document.getElementById('city-val').textContent=''; window.__clearedCity = true;"><i class="anticon atsx-select-clear-icon"><svg width="1em" height="1em"></svg></i></span>
              <span class="atsx-select-arrow"><i data-cy="arrow" class="anticon atsx-select-arrow-icon"><svg width="1em" height="1em"></svg></i></span>
            </div>
          </div>
        </span></div></div>
        <div class="atsx-col atsx-form-item-control-wrapper" style="margin-top:12px;"><div class="atsx-form-item-control has-success"><span class="atsx-form-item-children">
          <div id="hometown_city_code" class="atsx-select-lg atsx-select-theme-default atsx-select atsx-select-enabled atsx-select-allow-clear" style="width:280px;height:40px;border:1px solid #ccc;" onclick="window.__openedHometown = true">
            <div class="atsx-select-selection atsx-select-selection--single" role="combobox" aria-expanded="false" tabindex="0">
              <div class="atsx-select-selection__rendered" data-cy="contentRender">
                <div data-cy="selectedValue" class="atsx-select-selection-selected-value"><span id="home-val" data-cy-value="中国大陆">中国大陆</span></div>
              </div>
              <span class="atsx-select-selection__clear" unselectable="on" data-cy="clear" onmousedown="event.stopPropagation(); event.preventDefault(); document.getElementById('home-val').textContent=''; this.remove(); window.__clearedHometown = true;"><i class="anticon atsx-select-clear-icon"><svg width="1em" height="1em"></svg></i></span>
              <span class="atsx-select-arrow"><i data-cy="arrow" class="anticon atsx-select-arrow-icon"><svg width="1em" height="1em"></svg></i></span>
            </div>
          </div>
        </span></div></div>
        <h2>实习经历</h2>
        <div class="atsx-form-item">
          <div class="atsx-form-item-label"><label>起止时间</label></div>
          <div class="atsx-date-picker atsx-date-picker-period-month" style="display:flex;width:280px;height:36px;">
            <div class="atsx-date-picker-period-month-label"><span>YYYY</span><span>-</span><span>MM</span></div>
            <div class="atsx-date-picker-period-month-label"><span>YYYY</span><span>-</span><span>MM</span></div>
          </div>
        </div>
        </body></html>"""
        page = self._load_page(html)
        try:
            clr = page.evaluate("() => window.__dispatchExtMsg({ type: 'CLEAR_FORM' })")
            self.assertTrue(clr["success"], clr)
            state = page.evaluate("""() => ({
                cityVal: document.getElementById('city-val').textContent,
                clearedCity: !!window.__clearedCity,
                openedCity: !!window.__openedDropdown,
                homeVal: document.getElementById('home-val').textContent,
                clearedHome: !!window.__clearedHometown,
                openedHome: !!window.__openedHometown,
            })""")
            self.assertEqual(state["cityVal"], "")
            self.assertTrue(state["clearedCity"])
            self.assertFalse(state["openedCity"])
            self.assertEqual(state["homeVal"], "")
            self.assertTrue(state["clearedHome"])
            self.assertFalse(state["openedHome"])

            diag = page.evaluate("() => window.__dispatchExtMsg({ type: 'EXPORT_DOM_DIAGNOSTICS' })")
            exp_card = next(c for c in diag["data"]["cards"] if c["section"] == "实习经历")
            self.assertEqual([f["fieldType"] for f in exp_card["fields"]], ["startDate", "endDate"])
            self.assertEqual([f["hasValue"] for f in exp_card["fields"]], [False, False])
            self.assertEqual(exp_card["fields"][0]["label"], "起止时间")
        finally:
            page.close()

    def test_searchable_combobox_cascader_and_layered_date_picker(self) -> None:
        """验证可搜索下拉框（输入后必须点选具体项）、多级地区树选择、以及先选年再选月的分层日期控件。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <section>
          <h2>基础信息</h2>
          <div class="atsx-form-item">
            <label>所在地</label>
            <div id="loc-select" class="atsx-select" style="width:260px;height:36px;border:1px solid #ccc;">
              <div class="atsx-select-selection" role="combobox" aria-controls="loc-popup" tabindex="0" style="width:100%;height:36px;" onclick="openLocPopup()">
                <div class="atsx-select-selection-selected-value" id="loc-val"></div>
              </div>
            </div>
          </div>
        </section>
        <section>
          <h2>教育经历</h2>
          <div class="atsx-form-item">
            <label>学校</label>
            <div class="atsx-select" style="width:260px;height:36px;border:1px solid #ccc;">
              <div class="atsx-select-selection" role="combobox" style="width:100%;height:36px;">
                <input id="school-inp" class="atsx-select-search__field" value="" oninput="onSchoolSearch(this.value)" onblur="clearPopups()" />
                <span id="school-committed" style="display:none;"></span>
              </div>
            </div>
          </div>
          <div class="atsx-form-item">
            <label>学历</label>
            <div class="atsx-select" style="width:260px;height:36px;border:1px solid #ccc;">
              <div class="atsx-select-selection" role="combobox" aria-controls="deg-popup" tabindex="0" style="width:100%;height:36px;" onclick="openDegPopup()">
                <div class="atsx-select-selection-selected-value" id="deg-val"></div>
              </div>
            </div>
          </div>
          <div class="atsx-form-item">
            <div class="atsx-form-item-label"><label>起止时间</label></div>
            <div class="atsx-date-picker atsx-date-picker-period-month" style="display:flex;gap:12px;width:280px;height:36px;">
              <div id="start-half" class="atsx-date-picker-period-month-label" onclick="openLayeredDate('start-half')"><span>YYYY</span><span>-</span><span>MM</span></div>
              <div id="end-half" class="atsx-date-picker-period-month-label" onclick="openLayeredDate('end-half')"><span>YYYY</span><span>-</span><span>MM</span></div>
            </div>
          </div>
        </section>
        <section>
          <h2>奖项 / 荣誉</h2>
          <div class="atsx-form-item">
            <label>奖项名称</label>
            <input id="award-name" class="atsx-input" value="" />
          </div>
          <div class="atsx-form-item">
            <label>获奖时间</label>
            <input id="award-year-only" class="atsx-input" value="" oninput="if (!/^\\d{0,4}$/.test(this.value)) this.value = '';" />
          </div>
        </section>
        <section>
          <h2>语言能力</h2>
          <div class="atsx-form-item">
            <label>语言</label>
            <div class="atsx-select" style="width:260px;height:36px;border:1px solid #ccc;">
              <div class="atsx-select-selection" role="combobox" style="width:100%;height:36px;">
                <div class="atsx-select-selection-selected-value">英语</div>
              </div>
            </div>
          </div>
          <div class="atsx-form-item">
            <label>精通程度</label>
            <div class="atsx-select" style="width:260px;height:36px;border:1px solid #ccc;">
              <div class="atsx-select-selection" role="combobox" style="width:100%;height:36px;">
                <div class="atsx-select-selection-selected-value">日常会话</div>
              </div>
            </div>
          </div>
        </section>
        <script>
          function clearPopups() { document.querySelectorAll('.test-portal').forEach(n => n.remove()); }
          function openLocPopup() {
            clearPopups();
            const wrap = document.createElement('div');
            wrap.className = 'test-portal';
            wrap.style.height = '0px';
            const pop = document.createElement('div');
            pop.id = 'loc-popup';
            pop.style.cssText = 'position:fixed;left:40px;top:60px;width:220px;height:140px;background:#fff;border:1px solid #ccc;';
            const cn = document.createElement('div');
            cn.style.cssText = 'height:28px;cursor:pointer;';
            cn.textContent = '中国大陆';
            cn.onclick = (e) => {
              e.stopPropagation();
              pop.innerHTML = '';
              const sz = document.createElement('div');
              sz.style.cssText = 'height:28px;cursor:pointer;';
              sz.textContent = '苏州';
              sz.onclick = () => { document.getElementById('loc-val').textContent = '中国大陆/苏州'; wrap.remove(); };
              pop.appendChild(sz);
            };
            pop.appendChild(cn);
            wrap.appendChild(pop);
            document.body.appendChild(wrap);
          }
          function onSchoolSearch(q) {
            clearPopups();
            if (!q) return;
            const wrap = document.createElement('div');
            wrap.className = 'test-portal';
            wrap.style.height = '0px';
            const pop = document.createElement('div');
            pop.style.cssText = 'position:fixed;left:40px;top:120px;width:220px;height:100px;background:#fff;border:1px solid #ccc;';
            const li = document.createElement('li');
            li.style.cssText = 'height:28px;cursor:pointer;';
            li.textContent = '苏州大学';
            li.onclick = () => { document.getElementById('school-committed').textContent = '苏州大学'; wrap.remove(); };
            pop.appendChild(li);
            wrap.appendChild(pop);
            document.body.appendChild(wrap);
          }
          function openDegPopup() {
            clearPopups();
            const wrap = document.createElement('div');
            wrap.className = 'test-portal';
            wrap.style.height = '0px';
            const pop = document.createElement('div');
            pop.id = 'deg-popup';
            pop.style.cssText = 'position:fixed;left:40px;top:180px;width:220px;height:120px;background:#fff;border:1px solid #ccc;';
            for (const opt of ['本科', '硕士', '博士']) {
              const li = document.createElement('li');
              li.style.cssText = 'height:28px;cursor:pointer;';
              li.textContent = opt;
              li.onclick = () => { document.getElementById('deg-val').textContent = opt; wrap.remove(); };
              pop.appendChild(li);
            }
            wrap.appendChild(pop);
            document.body.appendChild(wrap);
          }
          function openLayeredDate(targetId) {
            clearPopups();
            const wrap = document.createElement('div');
            wrap.className = 'test-portal';
            wrap.style.height = '0px';
            const pop = document.createElement('div');
            pop.className = 'atsx-calendar';
            pop.style.cssText = 'position:fixed;left:40px;top:240px;width:220px;height:180px;background:#fff;border:1px solid #ccc;';
            for (const y of ['2020', '2024', '2027', '2028']) {
              const cell = document.createElement('div');
              cell.style.cssText = 'display:inline-block;width:60px;height:28px;cursor:pointer;';
              cell.textContent = y;
              cell.onclick = (e) => {
                e.stopPropagation();
                for (const m of ['01', '06', '09']) {
                  const mc = document.createElement('div');
                  mc.style.cssText = 'display:inline-block;width:50px;height:28px;cursor:pointer;';
                  mc.textContent = m;
                  mc.onclick = () => { document.getElementById(targetId).textContent = y + '-' + m; wrap.remove(); };
                  pop.appendChild(mc);
                }
              };
              pop.appendChild(cell);
            }
            wrap.appendChild(pop);
            document.body.appendChild(wrap);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                loc: document.getElementById('loc-val').textContent,
                schoolCommitted: document.getElementById('school-committed').textContent,
                deg: document.getElementById('deg-val').textContent,
                start: document.getElementById('start-half').textContent,
                end: document.getElementById('end-half').textContent,
                awardYear: document.getElementById('award-year-only').value,
            })""")
            self.assertEqual(vals["loc"], "中国大陆/苏州")
            self.assertEqual(vals["schoolCommitted"], "苏州大学")
            self.assertEqual(vals["deg"], "硕士")
            self.assertEqual(vals["start"], "2024-09")
            self.assertEqual(vals["end"], "2027-06")
            self.assertEqual(vals["awardYear"], "2025")

            harv = page.evaluate("() => window.__dispatchExtMsg({ type: 'HARVEST_FILLED_FIELDS' })")
            lang_fields = [f for f in harv["data"]["fields"] if f["section"] == "语言能力"]
            self.assertEqual(
                [(f["group"], f["label"], f["value"]) for f in lang_fields],
                [("英语", "语言", "英语"), ("英语", "精通程度", "日常会话")],
            )
        finally:
            page.close()

    def test_beisen_phoenix_select_label_and_styled_components_sections(self) -> None:
        """验证北森 phoenix-select 深层包装标签提取、styled-components 哈希类名大项识别与工作职责填充。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <div class="sc-a1">教育经历</div>
        <div class="sc-row">
          <div class="sc-lbl">学历</div>
          <div class="phoenix-select" style="width:260px;height:36px;border:1px solid #ccc;" onclick="openPhxDeg()">
            <div class="phoenix-select__selection"><div class="phoenix-select__rendered">
              <span class="phoenix-select__value" id="phx-deg-val"></span>
              <input class="phoenix-select__input phoenix-select__input--large" style="width:4px;height:20px;" value="" />
            </div></div>
          </div>
        </div>
        <div class="sc-row" style="margin-top:8px;">
          <div class="sc-lbl">开始时间</div>
          <div class="phoenix-select" style="width:260px;height:36px;border:1px solid #ccc;" onclick="openPhxDate()">
            <div class="phoenix-select__selection"><div class="phoenix-select__rendered">
              <input id="phx-start-val" class="phoenix-select__input phoenix-select__input--large" style="width:180px;height:24px;" value="" />
            </div></div>
          </div>
        </div>
        <div class="sc-a2" style="margin-top:20px;">工作经历</div>
        <div class="sc-row">
          <div class="sc-lbl">工作职责</div>
          <textarea id="phx-duty" class="phoenix-textarea__realTextarea" style="width:300px;height:60px;"></textarea>
        </div>
        <div class="sc-a3" style="margin-top:20px;">项目经历</div>
        <div class="sc-row">
          <div class="sc-lbl">职务</div>
          <input id="phx-proj-role" class="phoenix-input__input" value="" />
        </div>
        <script>
          function openPhxDeg() {
            document.querySelectorAll('.phoenix-select-dropdown').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'phoenix-select-dropdown';
            pop.style.cssText = 'position:fixed;left:40px;top:80px;width:200px;height:120px;background:#fff;border:1px solid #ccc;';
            for (const opt of ['本科', '硕士', '博士']) {
              const li = document.createElement('li');
              li.style.cssText = 'height:28px;cursor:pointer;';
              li.textContent = opt;
              li.onclick = () => { document.getElementById('phx-deg-val').textContent = opt; pop.remove(); };
              pop.appendChild(li);
            }
            document.body.appendChild(pop);
          }
          function openPhxDate() {
            document.querySelectorAll('.phoenix-date-picker').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'phoenix-date-picker';
            pop.style.cssText = 'position:fixed;left:40px;top:120px;width:240px;height:180px;background:#fff;border:1px solid #ccc;';
            let curY = 2026;
            const renderMonths = () => {
              pop.innerHTML = '';
              const cal = document.createElement('div');
              cal.className = 'phoenix-calendar phoenix-calendar-month-calendar';
              const hdr = document.createElement('div');
              hdr.className = 'phoenix-calendar-header';
              const prev = document.createElement('a');
              prev.className = 'phoenix-calendar-prev-year-btn';
              prev.textContent = '«';
              prev.style.cursor = 'pointer';
              prev.onclick = (e) => { e.stopPropagation(); curY -= 1; renderMonths(); };
              const yBtn = document.createElement('span');
              yBtn.textContent = curY + '年';
              hdr.appendChild(prev);
              hdr.appendChild(yBtn);
              cal.appendChild(hdr);
              const tbl = document.createElement('table');
              const tr = document.createElement('tr');
              for (const m of ['1月', '6月', '9月']) {
                const td = document.createElement('td');
                const a = document.createElement('a');
                a.className = 'phoenix-calendar-month-panel-month';
                a.style.cssText = 'display:inline-block;width:54px;height:28px;cursor:pointer;';
                a.textContent = m;
                // 事件只绑在内层 <a> 上，验证不会只点外层 <td> 而漏触发
                a.onclick = (e) => {
                  e.stopPropagation();
                  const mm = m.replace('月', '').padStart(2, '0');
                  document.getElementById('phx-start-val').value = curY + '-' + mm;
                  pop.remove();
                };
                td.appendChild(a);
                tr.appendChild(td);
              }
              tbl.appendChild(tr);
              cal.appendChild(tbl);
              pop.appendChild(cal);
            };
            renderMonths();
            document.body.appendChild(pop);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            diag = page.evaluate("() => window.__dispatchExtMsg({ type: 'EXPORT_DOM_DIAGNOSTICS' })")
            sections = [c["section"] for c in diag["data"]["cards"]]
            self.assertIn("教育经历", sections)
            self.assertIn("实习经历", sections)
            self.assertIn("项目经历", sections)
            edu_card = next(c for c in diag["data"]["cards"] if c["section"] == "教育经历")
            self.assertEqual(edu_card["fields"][0]["label"], "学历")
            self.assertEqual(edu_card["fields"][0]["fieldType"], "degree")

            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                deg: document.getElementById('phx-deg-val').textContent,
                start: document.getElementById('phx-start-val').value,
                duty: document.getElementById('phx-duty').value,
                projRole: document.getElementById('phx-proj-role').value,
            })""")
            self.assertEqual(vals["deg"], "硕士")
            self.assertEqual(vals["start"], "2024-09")
            self.assertIn("智能助手", vals["duty"])
            self.assertEqual(vals["projRole"], "核心开发")
        finally:
            page.close()

    def test_auto_add_missing_cards_for_education_and_projects(self) -> None:
        """验证页面初始仅有 1 段教育/1 段项目时，自动点击对应区块「+ 添加」补齐数量并全部填满，且绝不误点「+ 添加文件」。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <button id="decoy-upload" onclick="window.__clickedUpload = true">+ 添加文件</button>
        <section>
          <h2>教育经历</h2>
          <div id="edu-list">
            <div class="card"><label>学校名称</label><input class="edu-school" value="" /></div>
          </div>
          <button id="add-edu" onclick="addEdu()">+ 添加教育经历</button>
        </section>
        <section style="margin-top:24px;">
          <h2>项目经历</h2>
          <div id="proj-list">
            <div class="card"><label>项目名称</label><input class="proj-name" value="" /></div>
          </div>
          <button id="add-proj" onclick="addProj()">+ 添加</button>
        </section>
        <script>
          function addEdu() {
            const d = document.createElement('div');
            d.className = 'card';
            d.innerHTML = '<label>学校名称</label><input class="edu-school" value="" />';
            document.getElementById('edu-list').appendChild(d);
          }
          function addProj() {
            const d = document.createElement('div');
            d.className = 'card';
            d.innerHTML = '<label>项目名称</label><input class="proj-name" value="" />';
            document.getElementById('proj-list').appendChild(d);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            res = page.evaluate("""() => ({
                clickedUpload: !!window.__clickedUpload,
                schools: Array.from(document.querySelectorAll('.edu-school')).map(el => el.value),
                projects: Array.from(document.querySelectorAll('.proj-name')).map(el => el.value),
            })""")
            self.assertFalse(res["clickedUpload"])
            self.assertEqual(res["schools"], ["苏州大学", "河南工业大学"])
            self.assertEqual(
                res["projects"],
                ["报名材料智能审核系统", "企业级EHR Agentic AI业务自动化", "求职本地工作台 Career Hub"],
            )
        finally:
            page.close()

    def test_moka_new_password_autocomplete_and_invalid_labels(self) -> None:
        """验证 Moka 站点 autocomplete=new-password 不被误杀、必填项未填写/-不抢标签、导航搜索框与是否调剂不被误填。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <header class="navbar"><input id="nav-search" class="navbar-search-input-xyz" placeholder="搜索职位" value="" /></header>
        <section>
          <h2>基本信息</h2>
          <div class="form-item">
            <div class="item-label">姓名</div>
            <div class="error-label">必填项未填写</div>
            <input id="moka-name" class="sd-Input-input" autocomplete="new-password" value="" />
          </div>
          <div class="form-item">
            <div class="item-label">是否接受岗位调剂</div>
            <input id="moka-adjust" class="sd-Input-input" value="" />
          </div>
          <div class="form-item">
            <div class="item-label">最高学历</div>
            <div class="sd-Select-container-abc" onclick="openMokaDeg()">
              <input id="moka-deg" class="sd-Input-input sd-Input-has-suffix" value="" />
            </div>
          </div>
        </section>
        <section>
          <h2>教育经历</h2>
          <div class="form-item">
            <div class="item-label">学校名称</div>
            <input id="moka-school" class="sd-Input-input sd-Input-has-suffix" autocomplete="new-password" value="" oninput="openMokaSchool(this.value)" onblur="document.querySelectorAll('.sd-Dropdown-menu-xyz').forEach(n=>n.remove())" />
            <span id="moka-school-picked" style="display:none;"></span>
          </div>
        </section>
        <section>
          <h2>实习经历</h2>
          <div class="form-item">
            <div class="item-label">公司名称</div>
            <input id="moka-company" class="sd-Input-input" autocomplete="new-password" value="" />
          </div>
          <div class="form-item">
            <div class="item-label">职位名称</div>
            <input id="moka-pos" class="sd-Input-input" autocomplete="new-password" value="" />
          </div>
        </section>
        <section>
          <h2>项目经历</h2>
          <div class="form-item">
            <div class="item-label">项目名称</div>
            <input id="moka-proj" class="sd-Input-input" autocomplete="new-password" value="" />
          </div>
        </section>
        <section>
          <h2>奖项 / 荣誉</h2>
          <div class="form-item">
            <div class="item-label">获奖时间</div>
            <div style="display:flex;gap:8px;">
              <input id="moka-award-year" class="sd-Input-input sd-Input-has-suffix" value="" onclick="openMokaAwardYear()" />
              <input id="moka-award-month" class="sd-Input-input sd-Input-has-suffix" value="" onclick="openMokaAwardMonth()" />
            </div>
          </div>
          <div class="form-item">
            <div class="item-label">奖项名称</div>
            <input id="moka-award" class="sd-Input-input" autocomplete="new-password" value="" />
          </div>
        </section>
        <script>
          function openMokaDeg() {
            document.querySelectorAll('.sd-Dropdown-menu-xyz').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'sd-Dropdown-menu-xyz';
            pop.style.cssText = 'position:fixed;left:40px;top:120px;width:200px;height:120px;background:#fff;border:1px solid #ccc;';
            for (const opt of ['本科', '硕士', '博士']) {
              const li = document.createElement('li');
              li.style.cssText = 'height:28px;cursor:pointer;';
              li.textContent = opt;
              li.onclick = () => { document.getElementById('moka-deg').value = opt; pop.remove(); };
              pop.appendChild(li);
            }
            document.body.appendChild(pop);
          }
          function openMokaSchool(q) {
            document.querySelectorAll('.sd-Dropdown-menu-xyz').forEach(n => n.remove());
            if (!q) return;
            const pop = document.createElement('div');
            pop.className = 'sd-Dropdown-menu-xyz';
            pop.style.cssText = 'position:fixed;left:40px;top:160px;width:220px;height:100px;background:#fff;border:1px solid #ccc;';
            const li = document.createElement('li');
            li.style.cssText = 'height:28px;cursor:pointer;';
            li.textContent = '苏州大学';
            li.onclick = () => { document.getElementById('moka-school-picked').textContent = '苏州大学'; pop.remove(); };
            pop.appendChild(li);
            document.body.appendChild(pop);
          }
          function openMokaAwardYear() {
            document.querySelectorAll('.sd-Dropdown-menu-xyz').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'sd-Dropdown-menu-xyz';
            pop.style.cssText = 'position:fixed;left:40px;top:200px;width:160px;height:140px;background:#fff;border:1px solid #ccc;';
            for (const y of ['2026', '2025', '2024', '2023']) {
              const li = document.createElement('li');
              li.style.cssText = 'height:28px;cursor:pointer;';
              li.textContent = y;
              li.onclick = () => { document.getElementById('moka-award-year').value = y; pop.remove(); };
              pop.appendChild(li);
            }
            document.body.appendChild(pop);
          }
          function openMokaAwardMonth() {
            document.querySelectorAll('.sd-Dropdown-menu-xyz').forEach(n => n.remove());
            const pop = document.createElement('div');
            pop.className = 'sd-Dropdown-menu-xyz';
            pop.style.cssText = 'position:fixed;left:220px;top:200px;width:160px;height:180px;background:#fff;border:1px solid #ccc;';
            for (const m of ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12']) {
              const li = document.createElement('li');
              li.style.cssText = 'height:20px;cursor:pointer;';
              li.textContent = m;
              li.onclick = () => { document.getElementById('moka-award-month').value = m; pop.remove(); };
              pop.appendChild(li);
            }
            document.body.appendChild(pop);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                nav: document.getElementById('nav-search').value,
                name: document.getElementById('moka-name').value,
                adjust: document.getElementById('moka-adjust').value,
                deg: document.getElementById('moka-deg').value,
                schoolPicked: document.getElementById('moka-school-picked').textContent,
                company: document.getElementById('moka-company').value,
                pos: document.getElementById('moka-pos').value,
                proj: document.getElementById('moka-proj').value,
                award: document.getElementById('moka-award').value,
                awardYear: document.getElementById('moka-award-year').value,
                awardMonth: document.getElementById('moka-award-month').value,
            })""")
            self.assertEqual(vals["nav"], "")
            self.assertEqual(vals["name"], "贾文聪")
            self.assertEqual(vals["adjust"], "")
            self.assertEqual(vals["deg"], "硕士")
            self.assertEqual(vals["schoolPicked"], "苏州大学")
            self.assertEqual(vals["company"], "广东锐博软件科技有限公司")
            self.assertEqual(vals["pos"], "AI应用开发实习生")
            self.assertEqual(vals["proj"], "报名材料智能审核系统")
            self.assertEqual(vals["award"], "苏州大学研究生学业奖学金一等奖")
            self.assertEqual(vals["awardYear"], "2025")
            self.assertEqual(vals["awardMonth"], "10")
        finally:
            page.close()

    def test_moka_nested_sd_dropdown_leaf_click_and_label_stability(self) -> None:
        """验证 Moka Sugar Design 嵌套浮层（挂在 sd-Dropdown-container 内部、onClick 在内层 sd-Menu-content-item）可正常点选，且填后标签不被 sd-Input-display-value 覆盖。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <section>
          <h2>个人信息</h2>
          <div class="field-wrap">
            <div class="field-title">性别 *</div>
            <div class="sd-Dropdown-container-1CigZ" id="gender-dd">
              <label class="sd-Input-container-2S_vM sd-Select-container-1Eq4x" onclick="toggleGenderMenu()">
                <span class="sd-Input-display-value-RwqDy" id="gender-val"></span>
                <input id="gender-inp" type="text" class="sd-Input-input-10L0t sd-Input-has-addon-3djHe" placeholder="请选择" value="" />
              </label>
              <span id="gender-portal"></span>
            </div>
          </div>
        </section>
        <script>
          function toggleGenderMenu() {
            const portal = document.getElementById('gender-portal');
            if (portal.children.length > 0) return;
            const dd = document.createElement('div');
            dd.className = 'sd-Dropdown-dropdown-GmACl';
            dd.style.cssText = 'position:fixed;left:40px;top:110px;width:220px;height:100px;background:#fff;border:1px solid #ccc;';
            for (const opt of ['男', '女']) {
              const outer = document.createElement('div');
              outer.className = 'sd-Select-common-item-3YCIH';
              outer.style.cssText = 'height:34px;';
              const inner = document.createElement('div');
              inner.className = 'sd-Menu-content-item-3BOO1';
              inner.style.cssText = 'height:34px;cursor:pointer;';
              inner.onclick = (e) => {
                e.stopPropagation();
                document.getElementById('gender-val').textContent = opt;
                portal.innerHTML = '';
              };
              const leaf = document.createElement('div');
              leaf.className = 'option-label-p2B4XVc4Pn';
              leaf.style.cssText = 'height:20px;';
              leaf.textContent = opt;
              inner.appendChild(leaf);
              outer.appendChild(inner);
              dd.appendChild(outer);
            }
            portal.appendChild(dd);
          }
        </script>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            res = page.evaluate("""() => ({
                displayVal: document.getElementById('gender-val').textContent,
                popupOpen: document.getElementById('gender-portal').children.length > 0,
            })""")
            self.assertEqual(res["displayVal"], "男")
            self.assertFalse(res["popupOpen"])

            diag = page.evaluate("() => window.__dispatchExtMsg({ type: 'EXPORT_DOM_DIAGNOSTICS' })")
            self.assertTrue(diag["success"], diag)
            personal = [c for c in diag["data"]["cards"] if c["section"] == "基本信息"]
            self.assertEqual(len(personal), 1)
            gender_field = personal[0]["fields"][0]
            self.assertEqual(gender_field["label"], "性别")
            self.assertTrue(gender_field["hasValue"])
        finally:
            page.close()

    def test_beisen_zhiye_field_label_with_certificate_does_not_hijack_education(self) -> None:
        """验证北森 zhiye.com 表单中「外语证书/分数」字段标签绝不会被误判为「奖项/荣誉」大项标题，导致后续学校/专业被错填奖学金名称；且「外语技能」不被误填编程技能。"""
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:24px;">
        <div class="sc-sec1">
          <div class="sc-h1" style="font-size:18px;font-weight:700;">基本信息</div>
          <div class="phoenix-form__item">
            <label class="phoenix-form__label">姓名</label>
            <input id="f-name" class="phoenix-input__input" value="" />
          </div>
          <div class="phoenix-form__item">
            <label class="phoenix-form__label">其它外语技能</label>
            <input id="f-lang-skill" class="phoenix-input__input" value="" />
          </div>
          <div class="phoenix-form__item">
            <label class="phoenix-form__label">外语证书/分数</label>
            <input id="f-lang-cert" class="phoenix-input__input" value="" />
          </div>
        </div>
        <div class="sc-sec2" style="margin-top:20px;">
          <div class="sc-h2" style="font-size:18px;font-weight:700;">教育经历</div>
          <div class="phoenix-form__item">
            <label class="phoenix-form__label">学校名称</label>
            <input id="f-school" class="phoenix-input__input" value="" />
          </div>
          <div class="phoenix-form__item">
            <label class="phoenix-form__label">专业名称</label>
            <input id="f-major" class="phoenix-input__input" value="" />
          </div>
        </div>
        </body></html>"""
        page = self._load_page(html)
        try:
            resp = page.evaluate("() => window.__dispatchExtMsg({ type: 'FILL_FORM', payload: { onlyEmpty: false } })")
            self.assertTrue(resp["success"], resp)
            vals = page.evaluate("""() => ({
                name: document.getElementById('f-name').value,
                langSkill: document.getElementById('f-lang-skill').value,
                langCert: document.getElementById('f-lang-cert').value,
                school: document.getElementById('f-school').value,
                major: document.getElementById('f-major').value,
            })""")
            self.assertEqual(vals["name"], "贾文聪")
            self.assertEqual(vals["langSkill"], "")
            self.assertEqual(vals["langCert"], "")
            self.assertEqual(vals["school"], "苏州大学")
            self.assertEqual(vals["major"], "软件工程")
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
