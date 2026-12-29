"""内置投递浏览器：由应用托管的 Edge 窗口（Playwright 持久化上下文）。

为什么不用 iframe 嵌进工作台：
- 多数招聘站点带 X-Frame-Options / CSP frame-ancestors，iframe 直接白屏；
- 即使能显示，跨域 iframe 也无法注入脚本，后续「自动填表」做不了。

本模块的做法：
- 点击「去投递」时由后端拉起一个独立浏览器窗口（优先系统 Edge，其次 Playwright 自带 Chromium）；
- 使用专用用户目录 `data/apply_profile` 保存登录态，不读取你日常浏览器的 Cookie；
- 浏览器在独立守护线程里运行，所有页面操作走同一线程（Playwright 同步 API 的线程约束）；
- 按 job_id 记住对应页面，后续自动填表 / 上传简历 / 检测提交结果直接复用该会话；
- 一键填表只填写、不点击「提交」：文本框、原生下拉、单选、简历附件、自定义下拉
  （Ant Design / Element 等），并对 React/Vue 受控输入做原生 setter + input/change 事件兜底；
  识别不了的字段原样留给用户，填完在界面列出「已填 / 需手动」清单；
- 招聘页往往先落到列表页 / 详情页，不一定直接是填写页：因此每个受控页面右下角注入一个
  悬浮按钮「一键填表」（Shadow DOM 隔离，可拖动，快捷键 Alt+Q），用户进入表单页后再点；
  按钮通过 context.expose_binding 回调到本线程执行填表，结果直接回显在浮窗里。
"""

from __future__ import annotations

import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .autofill import choose_option, guess_field, option_match_score

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROFILE_DIR = ROOT / "data" / "apply_profile"
AUTOFILL_LOG_PATH = ROOT / "data" / "autofill.log"


def _af_log(msg: str) -> None:
    try:
        AUTOFILL_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with AUTOFILL_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {msg}\n")
    except OSError:
        pass

EDGE_CANDIDATES = (
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/microsoft-edge",
    "/usr/bin/google-chrome",
)


class BrowserUnavailable(RuntimeError):
    """Playwright 未安装或浏览器无法启动时抛出。"""


def _find_browser_executable() -> str | None:
    for path in EDGE_CANDIDATES:
        if Path(path).is_file():
            return path
    return None


# ---------------------------------------------------------------------------
# 页面内脚本：扫描表单控件 / 受控输入兜底 / 单选点击
# ---------------------------------------------------------------------------

_EXTRACT_JS = r"""
() => {
  const ATTR = 'data-ch-af';
  document.querySelectorAll('[' + ATTR + ']').forEach(el => el.removeAttribute(ATTR));
  const clean = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const clip = (s, n) => { s = clean(s); return s.length > n ? s.slice(0, n) : s; };
  const visible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  const textOf = (el) => clean(el ? (el.innerText || el.textContent || '') : '');
  const hasField = (el) => !!(el && el.querySelector && el.querySelector('input:not([type=hidden]),textarea,select,[contenteditable="true"]'));
  const CONTAINER_SEL = '.ant-form-item,.el-form-item,.arco-form-item,.ivu-form-item,.phoenix-form-item,.form-item,.form-group,.form-row,.field,.field-row,.field-wrap,.question,[class*="form-item"],[class*="formItem"],[class*="field-item"],[class*="fieldItem"],[class*="question-item"],[class*="form-row"],[class*="formRow"]';
  const LABEL_NODE_SEL = '.ant-form-item-label,.el-form-item__label,.arco-form-item-label-col,.ivu-form-item-label,.phoenix-form-item-label,legend,dt,label,.form-label,.label,.title,.field-title,.item-title,.question-title,[class*="label"],[class*="Label"],[class*="field-title"],[class*="fieldTitle"],[class*="item-title"],[class*="itemTitle"]';

  const dedicatedLabel = (container, excludeEl) => {
    if (!container || !container.querySelectorAll) return '';
    for (const n of container.querySelectorAll(LABEL_NODE_SEL)) {
      if (excludeEl && (n === excludeEl || n.contains(excludeEl))) continue;
      if (n.querySelector('input,textarea,select')) continue;
      const t = clip(textOf(n).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 60);
      if (t && !/^(请选择|请输入|请填写|必填|选填|\+?\d{2,4})$/.test(t)) return t;
    }
    return '';
  };

  const labelFromContainer = (el) => {
    let node = el.parentElement;
    for (let d = 0; node && d < 7; d++, node = node.parentElement) {
      if (node.matches && node.matches(CONTAINER_SEL)) {
        const t = dedicatedLabel(node, el);
        if (t) return t;
        if (node.querySelectorAll('input:not([type=hidden]),textarea,select').length <= 1) {
          const full = clip(textOf(node), 80);
          if (full) return full;
        }
        break;
      }
    }
    // 向上回溯 4 层找紧邻的前置纯文本兄弟节点（兼容北森 Phoenix / Moka 等自研表单布局）
    let cur = el;
    for (let up = 0; cur && up < 4; up++, cur = cur.parentElement) {
      let prev = cur.previousElementSibling;
      for (let i = 0; prev && i < 2; i++, prev = prev.previousElementSibling) {
        if (!hasField(prev)) {
          const t = clip(textOf(prev).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 40);
          if (t && !/^(请选择|请输入|请填写|中国大陆|\+86|必填|选填)$/.test(t)) return t;
        }
      }
    }
    return '';
  };

  const labelFor = (el) => {
    const aria = clip(el.getAttribute('aria-label'), 80);
    if (aria) return aria;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const t = clip(lb.split(/\s+/).map(id => textOf(document.getElementById(id))).filter(Boolean).join(' '), 80);
      if (t) return t;
    }
    if (el.id) {
      try {
        const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (l) { const t = clip(textOf(l), 80); if (t) return t; }
      } catch (e) {}
    }
    const wrap = el.closest('label');
    if (wrap && wrap.querySelectorAll('input:not([type=hidden]),textarea,select').length <= 1) {
      const t = clip(textOf(wrap), 80);
      if (t) return t;
    }
    const fromBox = labelFromContainer(el);
    if (fromBox) return fromBox;
    return wrap ? clip(textOf(wrap), 80) : '';
  };

  const optionLabel = (el) => {
    const wrap = el.closest('label');
    if (wrap && wrap.querySelectorAll('input[type=radio],input[type=checkbox]').length <= 1) {
      return clip(textOf(wrap), 40) || clip(el.value, 40);
    }
    if (el.id) {
      try {
        const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (l) { const t = clip(textOf(l), 40); if (t) return t; }
      } catch (e) {}
    }
    const sib = el.nextElementSibling;
    if (sib) { const t = clip(textOf(sib), 40); if (t) return t; }
    const parent = el.parentElement;
    if (parent && parent !== wrap) { const t = clip(textOf(parent), 40); if (t) return t; }
    return clip(el.value, 40);
  };

  const radioGroupLabel = (el) => {
    const fieldset = el.closest('fieldset');
    if (fieldset) {
      const lg = fieldset.querySelector('legend');
      if (lg) { const t = clip(textOf(lg), 80); if (t) return t; }
    }
    const name = el.getAttribute('name');
    let node = el.parentElement;
    for (let d = 0; node && d < 7; d++, node = node.parentElement) {
      const radios = Array.from(node.querySelectorAll('input[type=radio]'));
      const same = name ? radios.filter(r => r.getAttribute('name') === name) : radios;
      if (same.length < 2) continue;
      if (node.matches && node.matches(CONTAINER_SEL)) {
        const t = dedicatedLabel(node, el);
        if (t) return t;
      }
      const groupRoot = el.closest('[role="radiogroup"],.ant-radio-group,.el-radio-group,.radio-group,[class*="radio-group"],[class*="radioGroup"]');
      if (groupRoot && groupRoot.parentElement) {
        const parent = groupRoot.parentElement;
        const t = dedicatedLabel(parent, groupRoot);
        if (t) return t;
        let prev = groupRoot.previousElementSibling;
        if (prev && !hasField(prev)) { const pt = clip(textOf(prev), 60); if (pt) return pt; }
      }
      for (const child of node.children) {
        if (child.contains(el) || child.querySelector('input[type=radio]')) continue;
        const t = clip(textOf(child), 60);
        if (t) return t;
      }
      let sib = (groupRoot || el.parentElement).previousSibling;
      while (sib) {
        if (sib.nodeType === 3) { const t = clip(sib.textContent, 60); if (t) return t; }
        sib = sib.previousSibling;
      }
      break;
    }
    return '';
  };

  const controls = [];
  let idx = 0;
  const tag = (el) => { const i = idx++; el.setAttribute(ATTR, String(i)); return i; };

  // 自定义下拉（Ant Design / Element / Arco / iView / 北森 Phoenix 等）
  const customRoots = [];
  const CUSTOM_SELECT_SEL = '.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select,[role="combobox"]';
  document.querySelectorAll(CUSTOM_SELECT_SEL).forEach(el => {
    if (el.tagName === 'INPUT' || el.tagName === 'SELECT') return;
    if (!visible(el)) return;
    let root = el;
    const outer = el.closest('.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select');
    if (outer) root = outer;
    if (customRoots.some(r => r === root || r.contains(root) || root.contains(r))) return;
    if (root.querySelector('select')) return;
    const cls = String(root.className || '');
    if (/disabled/.test(cls) || root.getAttribute('aria-disabled') === 'true') return;
    const input = root.querySelector('input');
    if (input && input.disabled) return;
    customRoots.push(root);
    const label = labelFor(root) || labelFromContainer(root);
    const current = clip(root.innerText || (input && input.value) || '', 80);
    const i = tag(root);
    controls.push({
      idx: i, kind: 'custom_select', tag: root.tagName.toLowerCase(), type: 'custom_select',
      label: label,
      placeholder: clip(root.getAttribute('aria-label') || (input && input.getAttribute('placeholder')) || '', 80),
      aria: clip(root.getAttribute('aria-label') || '', 80),
      name: root.getAttribute('name') || (input && input.getAttribute('name')) || '',
      id: root.id || (input && input.id) || '',
      autocomplete: '', value: current, text: current,
      disabled: false, readonly: false, visible: true,
    });
  });

  // 原生控件
  document.querySelectorAll('input,textarea,select').forEach(el => {
    const tagName = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tagName === 'input' ? 'text' : tagName)).toLowerCase();
    if (tagName === 'input' && ['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) return;
    if (el.closest('.ant-select,.el-select,.arco-select,.ivu-select')) return;
    if (tagName === 'input' && type === 'file') {
      const label = labelFor(el);
      const i = tag(el);
      controls.push({
        idx: i, kind: 'file', tag: tagName, type: 'file', label: label,
        placeholder: clip(el.getAttribute('placeholder'), 80),
        aria: clip(el.getAttribute('aria-label'), 80),
        name: el.getAttribute('name') || '', id: el.id || '', autocomplete: '',
        value: '', disabled: !!el.disabled, readonly: false, visible: visible(el),
      });
      return;
    }
    if (!visible(el)) return;
    const disabled = !!el.disabled || el.getAttribute('aria-disabled') === 'true';
    const readonly = !!el.readOnly;
    const label = labelFor(el);
    const base = {
      tag: tagName, type: type, label: label,
      placeholder: clip(el.getAttribute('placeholder'), 80),
      aria: clip(el.getAttribute('aria-label'), 80),
      name: el.getAttribute('name') || '', id: el.id || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      disabled: disabled, readonly: readonly, visible: true,
    };
    if (type === 'radio' || type === 'checkbox') {
      const optText = optionLabel(el);
      const group = type === 'radio' ? radioGroupLabel(el) : '';
      const i = tag(el);
      controls.push(Object.assign({}, base, {
        idx: i, kind: type, label: group || label, option_text: optText,
        value: el.value || '', checked: !!el.checked,
      }));
      return;
    }
    if (tagName === 'select') {
      const options = Array.from(el.options).map(o => ({
        value: o.value || '', text: clip(o.text || o.label || '', 80),
      }));
      const i = tag(el);
      controls.push(Object.assign({}, base, { idx: i, kind: 'select', value: el.value || '', options: options }));
      return;
    }
    const i = tag(el);
    controls.push(Object.assign({}, base, { idx: i, kind: 'text', value: el.value || '' }));
  });
  return controls;
}
"""

# React / Vue 受控输入兜底：原生 setter + focus/input/change/blur 事件链
_JS_SET_VALUE = r"""
(el, value) => {
  const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const desc = Object.getOwnPropertyDescriptor(proto, 'value');
  const setter = desc && desc.set;
  el.dispatchEvent(new FocusEvent('focus', { bubbles: true }));
  if (setter) setter.call(el, value); else el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  el.dispatchEvent(new FocusEvent('blur', { bubbles: true }));
  return el.value;
}
"""

# 点击单选的可点区域（label 包裹或 label[for]）
_JS_CLICK_RADIO = r"""
(el) => {
  let wrap = el.closest('label');
  if (!wrap && el.id) {
    try { wrap = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); } catch (e) {}
  }
  if (!wrap) wrap = el.parentElement;
  if (wrap && wrap !== el) wrap.click(); else el.click();
  return true;
}
"""

# 页面内浮窗：右下角「一键填表」按钮 + Alt+Q 快捷键（每个受控页面 / iframe 只在顶层注入一次）
# 用 Shadow DOM + CSSOM 赋值（不用 <style> / innerHTML），避免被页面样式和 CSP 影响。
_PANEL_JS = r"""
(() => {
  // 子 iframe 内也监听 Alt+Q，避免光标停在表单 iframe 内时快捷键失灵
  if (window.top !== window) {
    if (window.__chIframeKeyInstalled) return;
    window.__chIframeKeyInstalled = true;
    window.addEventListener('keydown', (e) => {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.code === 'KeyQ' || e.key === 'q' || e.key === 'Q') {
        e.preventDefault();
        e.stopPropagation();
        try { window.top.postMessage({ __chTriggerAutofill: true }, '*'); } catch (err) {}
      }
    }, true);
    return;
  }
  if (window.__chPanelInstalled) {
    if (typeof window.__chMountPanel === 'function') {
      try { window.__chMountPanel(); } catch (e) {}
    }
    return;
  }
  window.__chPanelInstalled = true;

  const HOST_ID = 'ch-af-host';
  const POS_KEY = 'ch-af-pos';
  const FONT = '-apple-system, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif';

  let wrap = null, pill = null, card = null, busy = false, watchdog = null, dotsTimer = null;

  const stopTimers = () => {
    if (watchdog) { clearTimeout(watchdog); watchdog = null; }
    if (dotsTimer) { clearInterval(dotsTimer); dotsTimer = null; }
  };
  const finish = (fn) => {
    stopTimers();
    busy = false;
    setPillText('⚡ 一键填表', false);
    try { fn(); } catch (e) {}
  };

  const mk = (tag, style, text) => {
    const n = document.createElement(tag);
    if (style) Object.assign(n.style, style);
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  };

  const loadPos = () => {
    try {
      const p = JSON.parse(window.localStorage.getItem(POS_KEY) || 'null');
      if (p && typeof p.left === 'number' && typeof p.top === 'number') return p;
    } catch (e) {}
    return null;
  };
  const savePos = () => {
    try {
      const r = wrap.getBoundingClientRect();
      window.localStorage.setItem(POS_KEY, JSON.stringify({ left: Math.round(r.left), top: Math.round(r.top) }));
    } catch (e) {}
  };
  const applyPos = () => {
    const p = loadPos();
    if (!p) return;
    wrap.style.right = 'auto';
    wrap.style.bottom = 'auto';
    wrap.style.left = Math.min(Math.max(4, p.left), Math.max(4, window.innerWidth - 120)) + 'px';
    wrap.style.top = Math.min(Math.max(4, p.top), Math.max(4, window.innerHeight - 48)) + 'px';
  };

  const setPillText = (label, disabled) => {
    if (!pill) return;
    pill.textContent = '';
    pill.appendChild(mk('span', null, label));
    pill.appendChild(mk('span', {
      fontSize: '11px', fontWeight: '500', opacity: '0.85', marginLeft: '6px',
      border: '1px solid rgba(255,255,255,0.55)', borderRadius: '4px', padding: '0 4px',
    }, 'Alt+Q'));
    pill.disabled = !!disabled;
  };

  const closeCard = () => {
    if (card && card.parentNode) card.parentNode.removeChild(card);
    card = null;
    if (pill) pill.style.display = '';
  };

  const openCard = (build) => {
    if (!wrap) return;
    closeCard();
    card = mk('div', {
      width: '320px', maxWidth: 'calc(100vw - 32px)', background: '#ffffff',
      border: '1px solid #d0d7de', borderRadius: '12px',
      boxShadow: '0 10px 30px rgba(15,23,42,0.18)', padding: '12px 14px',
      color: '#1f2329', fontSize: '13px', lineHeight: '1.5', textAlign: 'left',
    });
    const head = mk('div', { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '6px' });
    head.appendChild(mk('strong', { fontSize: '13px' }, '一键填表'));
    const x = mk('button', {
      border: '0', background: 'transparent', color: '#6b7280', cursor: 'pointer',
      fontSize: '16px', lineHeight: '1', padding: '2px 4px',
    }, '×');
    x.type = 'button';
    x.title = '收起';
    x.addEventListener('click', closeCard);
    head.appendChild(x);
    card.appendChild(head);
    build(card);
    if (pill) pill.style.display = 'none';
    wrap.appendChild(card);
    try {
      const r = card.getBoundingClientRect();
      if (r.right > window.innerWidth - 8) {
        const w = wrap.getBoundingClientRect();
        wrap.style.right = 'auto';
        wrap.style.bottom = 'auto';
        wrap.style.left = Math.max(8, window.innerWidth - r.width - 8) + 'px';
        wrap.style.top = Math.max(8, w.top) + 'px';
      }
    } catch (e) {}
  };

  const tag = (text, bg, fg, bd) => mk('span', {
    padding: '1px 8px', borderRadius: '999px', fontSize: '12px',
    background: bg, color: fg, border: '1px solid ' + bd,
  }, text);

  const renderResult = (res) => {
    if (!res || res.busy) {
      openCard(body => body.appendChild(mk('p', {
        margin: '0', fontSize: '12px', color: '#4b5563',
      }, '正在填写中，请稍候…')));
      return;
    }
    if (res.error) {
      openCard(body => body.appendChild(mk('p', {
        margin: '0', fontSize: '12px', color: '#b91c1c', wordBreak: 'break-word',
      }, String(res.error))));
      return;
    }
    const entries = res.entries || [];
    const manual = res.manual || [];
    const filled = Number(res.filled || 0);
    const failed = Number(res.failed || 0);
    const noForm = Number(res.controls || 0) <= 1 || (entries.length === 0 && filled === 0 && manual.length <= 1);
    openCard(body => {
      if (noForm) {
        body.appendChild(mk('p', {
          margin: '0', fontSize: '12px', color: '#374151', wordBreak: 'break-word',
        }, '当前页面没有发现可填写的表单。请进入职位信息填写页后，再点一次「一键填表」或按 Alt+Q。'));
        return;
      }
      const sum = mk('div', { display: 'flex', flexWrap: 'wrap', gap: '6px', marginBottom: '6px' });
      if (filled) sum.appendChild(tag('已填 ' + filled, '#ecfdf5', '#047857', '#a7f3d0'));
      if (failed) sum.appendChild(tag('失败 ' + failed, '#fef2f2', '#b91c1c', '#fecaca'));
      if (manual.length) sum.appendChild(tag('需手动 ' + manual.length, '#f3f4f6', '#4b5563', '#e5e7eb'));
      if (!filled && !failed && !manual.length) sum.appendChild(tag('未填写任何字段', '#f3f4f6', '#4b5563', '#e5e7eb'));
      body.appendChild(sum);
      if (res.resume_file) {
        body.appendChild(mk('div', { fontSize: '12px', color: '#4b5563', marginBottom: '4px' }, '简历：' + res.resume_file));
      }
      if (manual.length) {
        body.appendChild(mk('div', {
          fontSize: '12px', color: '#4b5563', marginTop: '4px', wordBreak: 'break-word',
        }, '需手动填写：' + manual.join('、')));
      }
      const bad = entries.filter(e => e && e.status === 'failed');
      if (bad.length) {
        const ul = mk('ul', {
          margin: '6px 0 0', padding: '0', listStyle: 'none', maxHeight: '130px', overflow: 'auto',
        });
        for (const e of bad) {
          ul.appendChild(mk('li', {
            fontSize: '12px', color: '#374151', padding: '2px 0', wordBreak: 'break-word',
          }, (e.label || e.field || '') + '：' + (e.message || '填写失败')));
        }
        body.appendChild(ul);
      }
      body.appendChild(mk('div', {
        fontSize: '12px', color: '#6b7280', marginTop: '6px',
      }, '请核对后自行提交，协议勾选与验证码需手动完成。'));
      const actions = mk('div', { display: 'flex', gap: '8px', marginTop: '10px' });
      const again = mk('button', {
        border: '1px solid #2563eb', background: '#2563eb', color: '#fff',
        borderRadius: '8px', padding: '5px 10px', fontSize: '12px', cursor: 'pointer',
      }, '重新填写');
      again.type = 'button';
      again.addEventListener('click', () => trigger());
      const collapse = mk('button', {
        border: '1px solid #d0d7de', background: '#fff', color: '#1f2329',
        borderRadius: '8px', padding: '5px 10px', fontSize: '12px', cursor: 'pointer',
      }, '收起');
      collapse.type = 'button';
      collapse.addEventListener('click', closeCard);
      actions.appendChild(again);
      actions.appendChild(collapse);
      body.appendChild(actions);
    });
  };

  function trigger() {
    if (busy) return;
    if (!pill) mount();
    if (!pill) return;
    if (typeof window.__chAutofill !== 'function') {
      openCard(body => body.appendChild(mk('p', {
        margin: '0', fontSize: '12px', color: '#b91c1c',
      }, '当前窗口未启用填表服务，请从 Career Hub 重新打开此页面。')));
      return;
    }
    busy = true;
    closeCard();
    stopTimers();
    let dots = 0;
    setPillText('正在识别表单', true);
    dotsTimer = setInterval(() => {
      dots = (dots + 1) % 4;
      setPillText('正在识别表单' + '.'.repeat(dots), true);
    }, 600);
    watchdog = setTimeout(() => {
      if (!busy) return;
      finish(() => openCard(body => body.appendChild(mk('p', {
        margin: '0', fontSize: '12px', color: '#b91c1c', wordBreak: 'break-word',
      }, '填表超时（超过 60 秒）。已填字段仍保留在页面上，可直接核对或再点一次补填。'))));
    }, 60000);
    let p;
    try {
      p = window.__chAutofill();
    } catch (err) {
      p = Promise.reject(err);
    }
    Promise.resolve(p).then(res => {
      finish(() => renderResult(res));
    }).catch(err => {
      finish(() => {
        const msg = (err && err.message) ? String(err.message) : String(err || '未知错误');
        openCard(body => body.appendChild(mk('p', {
          margin: '0', fontSize: '12px', color: '#b91c1c', wordBreak: 'break-word',
        }, '填表失败：' + msg)));
      });
    });
  }

  const setupDrag = () => {
    let dragging = false, moved = false, sx = 0, sy = 0, sl = 0, st = 0;
    pill.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      const r = wrap.getBoundingClientRect();
      dragging = true;
      moved = false;
      sx = e.clientX;
      sy = e.clientY;
      sl = r.left;
      st = r.top;
      try { pill.setPointerCapture(e.pointerId); } catch (err) {}
    });
    pill.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - sx, dy = e.clientY - sy;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 5) return;
      moved = true;
      const w = wrap.offsetWidth, h = wrap.offsetHeight;
      const left = Math.min(Math.max(4, sl + dx), Math.max(4, window.innerWidth - w - 4));
      const top = Math.min(Math.max(4, st + dy), Math.max(4, window.innerHeight - h - 4));
      wrap.style.right = 'auto';
      wrap.style.bottom = 'auto';
      wrap.style.left = left + 'px';
      wrap.style.top = top + 'px';
    });
    const end = () => {
      if (!dragging) return;
      dragging = false;
      if (moved) savePos();
    };
    pill.addEventListener('pointerup', end);
    pill.addEventListener('pointercancel', end);
    pill.addEventListener('click', (e) => {
      if (moved) {
        moved = false;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      e.preventDefault();
      trigger();
    });
    pill.addEventListener('mouseenter', () => { if (!pill.disabled) pill.style.background = '#1d4ed8'; });
    pill.addEventListener('mouseleave', () => { pill.style.background = '#2563eb'; });
  };

  function mount() {
    if (!document.documentElement) return;
    if (document.getElementById(HOST_ID)) return;
    const host = document.createElement('div');
    host.id = HOST_ID;
    try { host.style.setProperty('all', 'initial'); } catch (e) {}
    document.documentElement.appendChild(host);
    let root;
    try {
      root = host.attachShadow({ mode: 'open' });
    } catch (e) {
      return;
    }
    wrap = mk('div', {
      position: 'fixed', right: '20px', bottom: '20px', zIndex: '2147483647',
      fontFamily: FONT, fontSize: '13px', lineHeight: '1.5', color: '#1f2329',
      textAlign: 'left', letterSpacing: 'normal', fontWeight: '400',
    });
    root.appendChild(wrap);
    pill = mk('button', {
      display: 'inline-flex', alignItems: 'center', padding: '9px 14px', borderRadius: '999px',
      border: '1px solid #2563eb', background: '#2563eb', color: '#fff', cursor: 'pointer',
      fontSize: '13px', fontWeight: '600', fontFamily: FONT, whiteSpace: 'nowrap',
      boxShadow: '0 6px 18px rgba(37,99,235,0.35)', userSelect: 'none', touchAction: 'none',
    });
    pill.type = 'button';
    pill.title = '一键填表（Alt+Q）';
    setPillText('⚡ 一键填表', false);
    setupDrag();
    wrap.appendChild(pill);
    applyPos();
  }

  window.__chMountPanel = mount;

  window.addEventListener('message', (e) => {
    if (e && e.data && e.data.__chTriggerAutofill) {
      trigger();
    }
  });

  window.addEventListener('keydown', (e) => {
    if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.code === 'KeyQ' || e.key === 'q' || e.key === 'Q') {
      e.preventDefault();
      e.stopPropagation();
      trigger();
    }
  }, true);

  const boot = () => {
    mount();
    try {
      if (window.MutationObserver && document.documentElement) {
        const mo = new MutationObserver(() => {
          if (!document.getElementById(HOST_ID)) mount();
        });
        mo.observe(document.documentElement, { childList: true });
      }
      // 兜底：部分 SPA 首屏水合或切换路由后会重建根节点，低频检查确保浮窗仍在
      setInterval(() => {
        if (!document.getElementById(HOST_ID)) mount();
      }, 2500);
    } catch (e) {}
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
"""

_OPTION_SELECTOR = (
    '.ant-select-item-option:visible, .el-select-dropdown__item:visible, '
    '.arco-select-option:visible, .ivu-select-item:visible, '
    '.phoenix-select-dropdown-menu-item:visible, [class*="select-item"]:visible, '
    '[role="option"]:visible, .ant-cascader-menu-item:visible'
)


def _to_date_value(value: str) -> str:
    s = value.strip()
    m = re.match(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})[-/.年](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-01"
    m = re.match(r"^(\d{4})$", s)
    if m:
        return f"{s}-06-30"
    return s


def _to_month_value(value: str) -> str:
    s = value.strip()
    m = re.match(r"^(\d{4})[-/.年](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{4})$", s)
    if m:
        return f"{s}-06"
    return s


def _entry(key: str, label: str, value: str, status: str, message: str = "") -> dict[str, Any]:
    return {"field": key, "label": label, "value": value, "status": status, "message": message}


def _display_label(ctrl: dict[str, Any]) -> str:
    return (ctrl.get("label") or ctrl.get("placeholder") or ctrl.get("name") or ctrl.get("id") or "").strip()


def _fill_text_control(loc: Any, ctrl: dict[str, Any], value: str) -> None:
    if loc.count() == 0:
        raise ValueError("控件已从页面移除（可能因表单重新渲染）")
    type_ = (ctrl.get("type") or "text").lower()
    v = value
    if type_ == "date":
        v = _to_date_value(value)
    elif type_ == "month":
        v = _to_month_value(value)
    elif type_ == "number":
        m = re.search(r"-?\d+(?:\.\d+)?", value)
        if not m:
            raise ValueError("该字段只接受数字")
        v = m.group(0)
    elif type_ == "tel":
        v = re.sub(r"[^\d+\-]", "", value) or value
    try:
        loc.scroll_into_view_if_needed(timeout=800)
    except Exception:
        pass
    try:
        loc.fill(v, timeout=1800)
    except Exception:
        loc.evaluate(_JS_SET_VALUE, v, timeout=1500)
    else:
        try:
            actual = loc.input_value(timeout=600)
        except Exception:
            actual = v
        if not actual and v:
            loc.evaluate(_JS_SET_VALUE, v, timeout=1500)
    if type_ in ("date", "month"):
        try:
            loc.press("Enter", timeout=800)
        except Exception:
            pass
    try:
        actual = loc.input_value(timeout=600)
    except Exception:
        actual = v
    if v and not actual:
        raise ValueError("输入后值未保留（可能为受控/只读控件）")


def _fill_select(loc: Any, ctrl: dict[str, Any], value: str) -> None:
    if loc.count() == 0:
        raise ValueError("下拉框已从页面移除")
    options = ctrl.get("options") or []
    chosen = choose_option(value, options)
    if not chosen:
        sample = " / ".join(o["text"] for o in options[:8] if o.get("text"))
        raise ValueError(f"下拉框没有匹配选项（可选：{sample or '空'}）")
    idx, opt = chosen
    try:
        loc.select_option(index=idx, timeout=1800)
    except Exception:
        loc.select_option(label=opt.get("text") or "", timeout=1800)


def _fill_radio(frame: Any, ctrl: dict[str, Any], value: str) -> None:
    loc = frame.locator(f'[data-ch-af="{ctrl["idx"]}"]')
    if loc.count() == 0:
        raise ValueError("单选控件已从页面移除")
    try:
        loc.check(timeout=1200, force=True)
    except Exception:
        try:
            loc.evaluate(_JS_CLICK_RADIO, timeout=1000)
        except Exception:
            pass
    frame.page.wait_for_timeout(100)
    try:
        checked = loc.is_checked(timeout=800)
    except Exception:
        checked = False
    if not checked:
        try:
            loc.evaluate(_JS_CLICK_RADIO, timeout=1000)
            frame.page.wait_for_timeout(120)
            checked = loc.is_checked(timeout=800)
        except Exception:
            checked = False
    if not checked:
        raise ValueError("单选未选中（可能为自定义组件）")


def _fill_custom_select(frame: Any, ctrl: dict[str, Any], value: str) -> None:
    loc = frame.locator(f'[data-ch-af="{ctrl["idx"]}"]')
    if loc.count() == 0:
        raise ValueError("下拉组件已从页面移除")
    before = ""
    try:
        before = (loc.inner_text(timeout=600) or "").strip()
    except Exception:
        pass
    try:
        loc.scroll_into_view_if_needed(timeout=800)
    except Exception:
        pass
    loc.click(timeout=1800)
    frame.page.wait_for_timeout(250)

    def pick() -> tuple[Any, int, int, str]:
        opts = frame.locator(_OPTION_SELECTOR)
        try:
            # 用带超时的 JS 批量读取所有可见选项文本，绝不无限挂起
            raw_texts = frame.locator("html").evaluate(
                """() => {
                  const sels = [
                    '.ant-select-item-option', '.el-select-dropdown__item',
                    '.arco-select-option', '.ivu-select-item',
                    '.phoenix-select-dropdown-menu-item', '[class*="select-item"]',
                    '[role="option"]', '.ant-cascader-menu-item'
                  ];
                  const nodes = [];
                  for (const s of sels) {
                    for (const el of document.querySelectorAll(s)) {
                      const st = window.getComputedStyle(el);
                      const r = el.getBoundingClientRect();
                      if (st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1) {
                        nodes.push((el.innerText || el.textContent || '').trim());
                        if (nodes.length >= 60) return nodes;
                      }
                    }
                  }
                  return nodes;
                }""",
                timeout=1200,
            )
            texts = [str(t or "").strip() for t in (raw_texts or [])]
        except Exception:
            texts = []
        best_i, best_s = -1, 0
        for i, t in enumerate(texts):
            s = option_match_score(value, t)
            if s > best_s:
                best_i, best_s = i, s
        chosen_text = texts[best_i] if best_i >= 0 else ""
        return opts, best_i, best_s, chosen_text

    opts, best_i, best_s, chosen_text = pick()
    if best_s <= 0:
        # 搜索型下拉：输入关键字触发异步选项
        try:
            frame.page.keyboard.type(value[:20], delay=20)
            frame.page.wait_for_timeout(450)
        except Exception:
            pass
        opts, best_i, best_s, chosen_text = pick()
    if best_s <= 0:
        try:
            frame.page.keyboard.press("Escape")
        except Exception:
            pass
        raise ValueError("下拉框中没有匹配选项")
    opts.nth(best_i).click(timeout=1800)
    frame.page.wait_for_timeout(180)
    try:
        after = (loc.inner_text(timeout=600) or "").strip()
    except Exception:
        after = ""
    try:
        after_input = loc.evaluate("el => (el.querySelector('input') || {}).value || ''", timeout=600)
    except Exception:
        after_input = ""
    combined = f"{after} {after_input}"
    if after and after != before:
        return
    if chosen_text and chosen_text[:4] in combined:
        return
    if after_input and after_input != before:
        return
    raise ValueError("下拉选择后值未变化")


FRAME_SCAN_TIMEOUT_MS = 2500
AUTOFILL_MAX_SECONDS = 35.0


def autofill_page(page: Any, values: dict[str, str], resume_file: str = "",
                  max_seconds: float = AUTOFILL_MAX_SECONDS) -> dict[str, Any]:
    """在当前页面（含所有 iframe）按 values 自动填表；只填不提交。

    整体有 max_seconds 上限；帧扫描与控件操作都有超时，避免页面里加载不出来的
    第三方 iframe / 慢组件把填表永远卡住。
    """
    t_start = time.monotonic()
    deadline = t_start + max(1.0, float(max_seconds))
    custom_keys = tuple(k[7:] for k in values if k.startswith("custom:"))
    report: dict[str, Any] = {
        "url": "", "title": "", "entries": [], "manual": [],
        "filled": 0, "failed": 0, "skipped": 0, "resume_file": "",
    }
    try:
        report["url"] = page.url
    except Exception:
        pass
    _af_log(f"start url={report['url'][:120]} max_s={max_seconds}")

    # 先滚到底再回顶，触发懒加载表单区块（用 locator.evaluate 带上超时，page.evaluate 没有超时参数）
    try:
        page.locator("html").evaluate(
            "() => window.scrollTo(0, document.documentElement.scrollHeight)", timeout=1500)
        page.wait_for_timeout(250)
        page.locator("html").evaluate("() => window.scrollTo(0, 0)", timeout=1500)
    except Exception:
        pass

    collected: list[tuple[Any, list[dict[str, Any]]]] = []
    scan_deadline = time.monotonic() + 6.0
    frames = list(page.frames)
    # 主帧优先扫描，整体帧扫描不超过 6 秒，避免大量隐藏第三方 iframe 拖慢启动
    frames.sort(key=lambda fr: 0 if fr == page.main_frame else 1)
    for frame in frames:
        if time.monotonic() > scan_deadline:
            break
        try:
            if frame.is_detached():
                continue
            # 未加载出文档的 iframe（第三方统计/客服/验证码等）没有执行上下文，
            # frame.evaluate 会一直等下去；wait_for_function 支持超时，跳过这类帧。
            handle = frame.wait_for_function(_EXTRACT_JS, polling=200, timeout=FRAME_SCAN_TIMEOUT_MS)
            try:
                controls = handle.json_value() or []
            finally:
                try:
                    handle.dispose()
                except Exception:
                    pass
        except Exception:
            continue
        if controls:
            collected.append((frame, controls))

    report["controls"] = sum(len(controls) for _, controls in collected)
    _af_log(f"+{time.monotonic()-t_start:.1f}s scanned {len(collected)}/{len(frames)} frames, controls={report['controls']}")

    # 选出「简历附件」目标：标签含 简历/resume/cv 优先，否则第一个文件控件
    file_target: tuple[Any, int] | None = None
    best_file_score = -1
    for frame, controls in collected:
        for c in controls:
            if c.get("kind") != "file":
                continue
            hint = " ".join(str(c.get(k) or "") for k in ("label", "placeholder", "aria", "name", "id")).lower()
            score = 2 if any(w in hint for w in ("简历", "resume", "cv", "附件")) else 0
            if score > best_file_score:
                best_file_score = score
                file_target = (frame, c["idx"])

    manual: list[str] = []
    manual_seen: set[str] = set()

    def add_manual(label: str) -> None:
        text = (label or "").strip()[:40]
        if text and text not in manual_seen and len(manual) < 20:
            manual_seen.add(text)
            manual.append(text)

    resume_used = False
    timed_out = False
    deferred_resume: tuple[Any, dict[str, Any], str] | None = None
    for frame, controls in collected:
        radio_groups: dict[str, list[dict[str, Any]]] = {}
        for c in controls:
            if c.get("kind") == "radio":
                gkey = str(c.get("name") or c.get("label") or c.get("idx"))
                radio_groups.setdefault(gkey, []).append(c)
        handled_radio: set[str] = set()

        for c in controls:
            kind = c.get("kind")
            if kind == "checkbox":
                continue  # 协议/隐私等勾选项留给用户
            label = _display_label(c)
            if timed_out or time.monotonic() > deadline:
                timed_out = True
                add_manual(label)
                report["skipped"] += 1
                continue
            if kind == "file":
                if not resume_file:
                    add_manual(label or "简历附件")
                    continue
                if file_target and (frame, c.get("idx")) == file_target and deferred_resume is None:
                    # 简历上传放到所有文本/下拉之后执行，避免招聘页「上传简历自动解析」重绘 DOM 导致后续字段失联
                    deferred_resume = (frame, c, label or "简历附件")
                else:
                    add_manual(label or "其他附件")
                continue

            if c.get("disabled"):
                add_manual(label)
                report["skipped"] += 1
                continue

            if kind == "radio":
                gkey = str(c.get("name") or c.get("label") or c.get("idx"))
                if gkey in handled_radio:
                    continue
                handled_radio.add(gkey)
                group = radio_groups.get(gkey, [c])
                group_label = group[0].get("label") or label
                key = guess_field(
                    group_label, placeholder=group[0].get("placeholder", ""),
                    aria=group[0].get("aria", ""), name=group[0].get("name", ""),
                    el_id=group[0].get("id", ""), custom_keys=custom_keys,
                )
                value = values.get(key, "") if key else ""
                if not key or not value:
                    add_manual(group_label)
                    report["skipped"] += 1
                    continue
                best_opt, best_score = None, 0
                for opt in group:
                    s = option_match_score(value, opt.get("option_text", ""), opt.get("value", ""))
                    if s > best_score:
                        best_opt, best_score = opt, s
                if not best_opt:
                    report["entries"].append(_entry(key, group_label, value, "failed",
                                                    "单选选项不匹配：" + " / ".join(o.get("option_text", "") for o in group[:6])))
                    continue
                try:
                    _fill_radio(frame, best_opt, value)
                    report["entries"].append(_entry(key, group_label, value, "filled"))
                except Exception as exc:  # noqa: BLE001
                    report["entries"].append(_entry(key, group_label, value, "failed", str(exc)))
                continue

            if c.get("readonly") and kind != "select":
                add_manual(label)
                report["skipped"] += 1
                continue

            key = guess_field(
                c.get("label", ""), placeholder=c.get("placeholder", ""),
                aria=c.get("aria", ""), name=c.get("name", ""), el_id=c.get("id", ""),
                autocomplete=c.get("autocomplete", ""), custom_keys=custom_keys,
            )
            value = values.get(key, "") if key else ""
            if not key:
                add_manual(label)
                report["skipped"] += 1
                continue
            if not value:
                add_manual(label)
                report["skipped"] += 1
                continue

            loc = frame.locator(f'[data-ch-af="{c["idx"]}"]')
            t_ctrl = time.monotonic()
            try:
                if kind == "select":
                    _fill_select(loc, c, value)
                elif kind == "custom_select":
                    _fill_custom_select(frame, c, value)
                else:
                    _fill_text_control(loc, c, value)
                report["entries"].append(_entry(key, label, value, "filled"))
                _af_log(f"+{time.monotonic()-t_start:.1f}s filled {kind}:{key} ({label[:20]}) in {time.monotonic()-t_ctrl:.2f}s")
            except Exception as exc:  # noqa: BLE001
                msg = str(exc).strip().splitlines()[0][:160] if str(exc) else "填写失败"
                report["entries"].append(_entry(key, label, value, "failed", msg))
                _af_log(f"+{time.monotonic()-t_start:.1f}s failed {kind}:{key} ({label[:20]}) in {time.monotonic()-t_ctrl:.2f}s: {msg}")

    # 最后再上传简历附件（避免顶部「上传简历自动解析」重绘表单打断其他字段）
    if deferred_resume is not None and not resume_used and time.monotonic() <= deadline:
        r_frame, r_ctrl, r_label = deferred_resume
        loc = r_frame.locator(f'[data-ch-af="{r_ctrl["idx"]}"]')
        try:
            loc.set_input_files(resume_file, timeout=4000)
            resume_used = True
            report["resume_file"] = Path(resume_file).name
            report["entries"].append(_entry("resume", r_label, Path(resume_file).name, "filled"))
            _af_log(f"+{time.monotonic()-t_start:.1f}s uploaded resume {Path(resume_file).name}")
        except Exception as exc:  # noqa: BLE001
            report["entries"].append(_entry("resume", r_label, Path(resume_file).name,
                                            "failed", f"上传失败：{exc}"))
            _af_log(f"+{time.monotonic()-t_start:.1f}s resume upload failed: {exc}")

    # 清理页面上的临时标记（locator.evaluate 带超时，避免卡在异常帧上）
    for frame, _ in collected:
        try:
            if frame.is_detached():
                continue
            frame.locator("html").evaluate(
                "() => document.querySelectorAll('[data-ch-af]').forEach(el => el.removeAttribute('data-ch-af'))",
                timeout=800)
        except Exception:
            pass

    report["filled"] = sum(1 for e in report["entries"] if e["status"] == "filled")
    report["failed"] = sum(1 for e in report["entries"] if e["status"] == "failed")
    report["manual"] = manual
    if not resume_used and resume_file:
        report["resume_file"] = ""
    _af_log(f"+{time.monotonic()-t_start:.1f}s done filled={report['filled']} failed={report['failed']} manual={len(manual)}")
    return report


class ApplyBrowser:
    """单例式浏览器控制器：open() 打开招聘页，autofill() 填表，status() 查看窗口，close() 关闭。

    页面内浮窗按钮通过 context.expose_binding 回调到本守护线程执行填表，
    所以线程空闲时会持续泵 Playwright 消息循环（见 _pump）。
    """

    def __init__(self, profile_dir: Path | None = None, headless: bool = False) -> None:
        self.profile_dir = Path(profile_dir or DEFAULT_PROFILE_DIR)
        self.headless = bool(headless)
        self._queue: queue.Queue[tuple[str, dict[str, Any], queue.Queue]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pw: Any = None
        self._ctx: Any = None
        self._pages: dict[str, Any] = {}
        self._page_jobs: dict[int, tuple[str, Any]] = {}
        self._popup_watched: dict[int, Any] = {}
        self._current_job_id: str = ""
        self._context_provider: Any = None
        self._filling = False
        self._last_panel_check = 0.0

    def set_autofill_context(self, provider: Any) -> None:
        """注册「job_id → 填表资料」回调，供页面内浮窗按钮取 profile / job / resume_file。"""
        self._context_provider = provider

    # ---------- 线程调度 ----------
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="apply-browser", daemon=True)
            self._thread.start()

    def _call(self, cmd: str, payload: dict[str, Any] | None = None, timeout: float = 90.0) -> Any:
        self._ensure_thread()
        reply: queue.Queue = queue.Queue(maxsize=1)
        self._queue.put((cmd, payload or {}, reply))
        try:
            ok, result = reply.get(timeout=timeout)
        except queue.Empty as exc:
            raise BrowserUnavailable("内置浏览器响应超时，请稍后重试") from exc
        if not ok:
            raise result
        return result

    def _run(self) -> None:
        while True:
            try:
                cmd, payload, reply = self._queue.get(timeout=0.05)
            except queue.Empty:
                # 空闲时泵一次消息循环，让页面浮窗按钮的绑定回调有机会被派发
                self._pump()
                continue
            try:
                if cmd == "open":
                    reply.put((True, self._open_task(payload.get("url", ""), payload.get("job_id", ""))))
                elif cmd == "autofill":
                    reply.put((True, self._autofill_task(payload)))
                elif cmd == "status":
                    reply.put((True, self._status_task()))
                elif cmd == "close":
                    reply.put((True, self._close_task()))
                elif cmd == "stop":
                    self._close_task()
                    reply.put((True, None))
                    return
                else:
                    reply.put((True, None))
            except Exception as exc:  # 交回调用线程按类型映射 HTTP 状态
                reply.put((False, exc))

    # ---------- 公开接口 ----------
    def open(self, url: str, job_id: str = "") -> dict[str, Any]:
        """在受控浏览器窗口打开招聘页（新标签页），返回最终 URL / 标题。"""
        url = (url or "").strip()
        if not url:
            raise ValueError("缺少招聘链接")
        return self._call("open", {"url": url, "job_id": job_id}, timeout=90.0)

    def autofill(self, job_id: str, *, url: str = "", profile: dict[str, Any] | None = None,
                 job: dict[str, Any] | None = None, resume_file: str = "") -> dict[str, Any]:
        """对指定职位的招聘页一键填表；页面未打开时自动打开后再填。只填不提交。"""
        return self._call("autofill", {
            "job_id": job_id, "url": url, "profile": profile or {},
            "job": job or {}, "resume_file": resume_file,
        }, timeout=180.0)

    def status(self) -> dict[str, Any]:
        """当前受控窗口是否打开及页面列表；未启动时不拉起浏览器。"""
        if self._thread is None or not self._thread.is_alive():
            return {"running": False, "pages": []}
        try:
            return self._call("status", timeout=10.0)
        except Exception:
            return {"running": False, "pages": []}

    def close(self) -> dict[str, Any]:
        if self._thread is None or not self._thread.is_alive():
            return {"closed": True}
        try:
            return self._call("close", timeout=15.0)
        except Exception:
            return {"closed": False}

    # ---------- 以下方法只在该守护线程内执行 ----------
    def _ensure_context(self) -> Any:
        if self._ctx is not None:
            try:
                if list(self._ctx.pages):
                    return self._ctx
            except Exception:
                pass
            # 用户把窗口关了：清理旧上下文后重新拉起
            try:
                self._ctx.close()
            except Exception:
                pass
            self._ctx = None
            self._pages.clear()
            self._page_jobs.clear()
            self._popup_watched.clear()
            self._current_job_id = ""
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        except ImportError as exc:
            raise BrowserUnavailable("内置浏览器需要安装 Playwright：pip install playwright") from exc
        if self._pw is None:
            self._pw = sync_playwright().start()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "user_data_dir": str(self.profile_dir),
            "headless": self.headless,
            "args": ["--no-first-run", "--disable-gpu", "--start-maximized"],
            "no_viewport": True,
        }
        exe = _find_browser_executable()
        if exe:
            kwargs["executable_path"] = exe
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:
            raise BrowserUnavailable(f"无法启动内置浏览器：{exc}") from exc
        # 页面浮窗：所有页面 / 新标签页 / 导航后都注入按钮与快捷键，按钮点击回到本线程执行填表
        try:
            # 给所有未显式指定超时的定位/动作一个上限，避免某个控件把填表拖死
            self._ctx.set_default_timeout(6000)
            self._ctx.expose_binding("__chAutofill", self._on_panel_autofill)
            self._ctx.add_init_script(_PANEL_JS)
            self._ctx.on("page", self._on_new_page)
            # 对上下文启动时已恢复的既有标签页也补挂事件与浮窗
            for existing in list(self._ctx.pages):
                self._on_new_page(existing)
                self._ensure_panel(existing)
        except Exception:
            pass
        return self._ctx

    def _ensure_panel(self, page: Any) -> None:
        """兜底注入浮窗脚本（防止初始页、多跳新标签页或 SPA 水合后浮窗丢失）。"""
        if page is None or self._filling:
            return
        try:
            if page.is_closed():
                return
            url = page.url or ""
            if not url.startswith(("http://", "https://")):
                return
            page.locator("html").evaluate(f"() => {{ {_PANEL_JS} }}", timeout=1200)
        except Exception:
            pass

    def _on_new_page(self, page: Any) -> None:
        """监听上下文内所有新标签页（含多级 target=_blank / window.open），自动归属当前职位并保底注入浮窗。"""
        if page is None:
            return
        if self._current_job_id:
            self._bind_page(self._current_job_id, page)
        self._watch_popup(page)
        try:
            page.on("domcontentloaded", lambda: self._ensure_panel(page))
            page.on("load", lambda: self._ensure_panel(page))
        except Exception:
            pass

    def _open_task(self, url: str, job_id: str) -> dict[str, Any]:
        ctx = self._ensure_context()
        page = None
        for p in list(ctx.pages):
            try:
                if p.url in ("", "about:blank"):
                    page = p
                    break
            except Exception:
                continue
        if page is None:
            page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as exc:
            try:
                if page.url in ("", "about:blank"):
                    page.close()
            except Exception:
                pass
            raise RuntimeError(f"打开招聘页失败：{exc}") from exc
        try:
            page.bring_to_front()
        except Exception:
            pass
        self._ensure_panel(page)
        if job_id:
            self._bind_page(job_id, page)
            self._watch_popup(page)
            try:
                page.on("domcontentloaded", lambda: self._ensure_panel(page))
                page.on("load", lambda: self._ensure_panel(page))
            except Exception:
                pass
        title = ""
        try:
            title = page.title()
        except Exception:
            pass
        return {"url": page.url, "title": title, "pages": len(ctx.pages)}

    def _bind_page(self, job_id: str, page: Any) -> None:
        if not job_id or page is None:
            return
        self._pages[job_id] = page
        self._page_jobs[id(page)] = (job_id, page)
        self._current_job_id = job_id

    def _job_id_for_page(self, page: Any) -> str:
        if page is not None:
            hit = self._page_jobs.get(id(page))
            if hit and hit[1] is page:
                return hit[0]
            for jid, p in self._pages.items():
                if p is page:
                    return jid
        return self._current_job_id

    def _watch_popup(self, page: Any) -> None:
        """点「投递」弹出新标签页时，把新页面也归到当前职位（浮窗仍可用）。"""
        if page is None or id(page) in self._popup_watched:
            return
        self._popup_watched[id(page)] = page

        def _on_popup(popup: Any) -> None:
            jid = self._job_id_for_page(page)
            if jid:
                self._bind_page(jid, popup)
            self._watch_popup(popup)
            self._ensure_panel(popup)

        try:
            page.on("popup", _on_popup)
        except Exception:
            pass

    def _pump(self) -> None:
        """空闲时驱动一次 Playwright 消息循环；每 1.5s 兜底检查所有标签页是否已挂载浮窗。"""
        if self._filling or self._ctx is None:
            return
        try:
            pages = list(self._ctx.pages)
        except Exception:
            return
        now = time.monotonic()
        need_check = (now - self._last_panel_check) >= 1.5
        if need_check:
            self._last_panel_check = now
            for p in pages:
                try:
                    if p.is_closed():
                        continue
                    url = p.url or ""
                    if not url.startswith(("http://", "https://")):
                        continue
                    if p.locator("#ch-af-host").count() == 0:
                        self._watch_popup(p)
                        self._ensure_panel(p)
                except Exception:
                    continue
        for p in pages:
            try:
                p.wait_for_timeout(80)
                return
            except Exception:
                continue

    def _live_page(self, job_id: str) -> Any:
        page = self._pages.get(job_id)
        if page is None:
            return None
        try:
            if page.is_closed():
                self._pages.pop(job_id, None)
                return None
        except Exception:
            self._pages.pop(job_id, None)
            return None
        return page

    def _resolve_context(self, job_id: str) -> tuple[dict[str, Any], dict[str, Any], str]:
        provider = self._context_provider
        if provider is None:
            raise ValueError("未配置填表资料，请从 Career Hub 打开招聘页后再试")
        data = provider(job_id) or {}
        return data.get("profile") or {}, data.get("job") or {}, str(data.get("resume_file") or "")

    def _run_autofill(self, page: Any, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        profile = payload.get("profile") or {}
        job = payload.get("job") or {}
        resume_file = str(payload.get("resume_file") or "")
        if not profile and not job:
            profile, job, resume_file = self._resolve_context(job_id)
        if page is None:
            raise RuntimeError("内置浏览器中没有可用页面")
        self._filling = True
        try:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(300)
            from .autofill import resolve_values
            values = resolve_values(profile, job)
            report = autofill_page(page, values, resume_file=resume_file)
        finally:
            self._filling = False
        report["job_id"] = str(job.get("id") or job_id or "")
        report["company"] = str(job.get("company") or "")
        report["position"] = str(job.get("position") or "")
        return report

    def _on_panel_autofill(self, source: Any, *args: Any) -> dict[str, Any]:
        """页面浮窗按钮 / Alt+Q 触发的填表回调（在 Playwright 绑定线程里同步执行）。"""
        page = source.get("page") if isinstance(source, dict) else None
        if self._filling:
            return {"busy": True}
        job_id = self._job_id_for_page(page)
        try:
            return self._run_autofill(page, job_id, {})
        except Exception as exc:  # noqa: BLE001
            text = str(exc).strip()
            msg = text.splitlines()[0][:200] if text else "自动填表失败"
            return {"error": msg}

    def _autofill_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        job_id = str(payload.get("job_id") or "")
        url = str(payload.get("url") or "").strip()
        ctx = self._ensure_context()
        page = self._live_page(job_id)
        if page is None:
            if not url:
                raise ValueError("请先在内置浏览器打开招聘页")
            self._open_task(url, job_id)
            page = self._live_page(job_id)
            if page is None:
                page = list(ctx.pages)[-1] if ctx.pages else None
        if page is None:
            raise RuntimeError("内置浏览器中没有可用页面")
        try:
            page.bring_to_front()
        except Exception:
            pass
        return self._run_autofill(page, job_id, payload)

    def _status_task(self) -> dict[str, Any]:
        if self._ctx is None:
            return {"running": False, "pages": []}
        pages = []
        try:
            for p in self._ctx.pages:
                item = {"url": p.url, "title": p.title()}
                try:
                    p.wait_for_function(
                        "() => !!document.getElementById('ch-af-host')", polling=200, timeout=800)
                    item["panel"] = True
                except Exception:
                    item["panel"] = False
                pages.append(item)
        except Exception:
            return {"running": False, "pages": []}
        return {"running": bool(pages), "pages": pages}

    def _close_task(self) -> dict[str, Any]:
        if self._ctx is not None:
            try:
                self._ctx.close()
            except Exception:
                pass
            self._ctx = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._pages.clear()
        self._page_jobs.clear()
        self._popup_watched.clear()
        self._current_job_id = ""
        return {"closed": True}


_default_browser = ApplyBrowser()


def get_apply_browser() -> ApplyBrowser:
    return _default_browser
