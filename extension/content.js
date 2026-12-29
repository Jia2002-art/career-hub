// Career Hub 浏览器扩展内容脚本：扫描表单 + React/Vue 原生写入 + 自定义下拉点击 + 页内轻提示
(() => {
  if (window.__chExtLoaded) return
  window.__chExtLoaded = true

  const ATTR = 'data-ch-ext-idx'
  const CONTAINER_SEL = [
    '.ant-form-item', '.el-form-item', '.arco-form-item', '.ivu-form-item', '.phoenix-form-item',
    '.form-item', '.form-group', '.form-row', '.field', '.field-row', '.field-wrap', '.question',
    '[class*="form-item"]', '[class*="formItem"]', '[class*="field-item"]', '[class*="fieldItem"]',
    '[class*="form-row"]', '[class*="formRow"]',
  ].join(',')
  const LABEL_SEL = [
    '.ant-form-item-label', '.el-form-item__label', '.arco-form-item-label-col', '.ivu-form-item-label',
    '.phoenix-form-item-label', 'legend', 'dt', 'label', '.form-label', '.label', '.title',
    '.field-title', '.item-title', '.question-title', '[class*="label"]', '[class*="Label"]',
    '[class*="field-title"]', '[class*="fieldTitle"]', '[class*="item-title"]', '[class*="itemTitle"]',
  ].join(',')
  const CUSTOM_SELECT_SEL = '.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select,[role="combobox"]'
  const OPTION_SEL = [
    '.ant-select-item-option', '.el-select-dropdown__item', '.arco-select-option',
    '.ivu-select-item', '.phoenix-select-dropdown-menu-item', '[class*="select-item"]',
    '[role="option"]', '.ant-cascader-menu-item',
  ].join(',')

  const clean = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim()
  const clip = (s, n) => { const t = clean(s); return t.length > n ? t.slice(0, n) : t }
  const textOf = (el) => clean(el ? (el.innerText || el.textContent || '') : '')
  const sleep = (ms) => new Promise(r => setTimeout(r, ms))

  const visible = (el) => {
    if (!el || !el.isConnected) return false
    const st = window.getComputedStyle(el)
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false
    const r = el.getBoundingClientRect()
    return r.width > 1 && r.height > 1
  }

  const hasField = (el) => !!(el && el.querySelector && el.querySelector('input:not([type=hidden]),textarea,select'))

  const dedicatedLabel = (box, excludeEl) => {
    if (!box || !box.querySelectorAll) return ''
    for (const n of box.querySelectorAll(LABEL_SEL)) {
      if (excludeEl && (n === excludeEl || n.contains(excludeEl))) continue
      if (n.querySelector('input,textarea,select')) continue
      const t = clip(textOf(n).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 60)
      if (t && !/^(请选择|请输入|请填写|必填|选填|\+?\d{2,4})$/.test(t)) return t
    }
    return ''
  }

  const labelFor = (el) => {
    const aria = clip(el.getAttribute('aria-label'), 60)
    if (aria) return aria
    if (el.id) {
      try {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`)
        if (l) { const t = clip(textOf(l), 60); if (t) return t }
      } catch {}
    }
    let node = el.parentElement
    for (let d = 0; node && d < 7; d++, node = node.parentElement) {
      if (node.matches && node.matches(CONTAINER_SEL)) {
        const t = dedicatedLabel(node, el)
        if (t) return t
        break
      }
    }
    let cur = el
    for (let up = 0; cur && up < 4; up++, cur = cur.parentElement) {
      let prev = cur.previousElementSibling
      for (let i = 0; prev && i < 2; i++, prev = prev.previousElementSibling) {
        if (!hasField(prev)) {
          const t = clip(textOf(prev).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 40)
          if (t && !/^(请选择|请输入|请填写|中国大陆|\+86|必填|选填)$/.test(t)) return t
        }
      }
    }
    return ''
  }

  function scanControls() {
    document.querySelectorAll(`[${ATTR}]`).forEach(el => el.removeAttribute(ATTR))
    const controls = []
    let idx = 0
    const tag = (el) => { const i = idx++; el.setAttribute(ATTR, String(i)); return i }

    // 1. 自定义下拉
    const customRoots = []
    document.querySelectorAll(CUSTOM_SELECT_SEL).forEach(el => {
      if (el.tagName === 'INPUT' || el.tagName === 'SELECT' || !visible(el)) return
      const outer = el.closest('.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select')
      const root = outer || el
      if (customRoots.some(r => r === root || r.contains(root) || root.contains(r))) return
      if (root.querySelector('select')) return
      const cls = String(root.className || '')
      if (/disabled/.test(cls) || root.getAttribute('aria-disabled') === 'true') return
      customRoots.push(root)
      const inp = root.querySelector('input')
      controls.push({
        idx: tag(root),
        kind: 'custom_select',
        type: 'custom_select',
        label: labelFor(root),
        placeholder: clip(root.getAttribute('aria-label') || inp?.getAttribute('placeholder') || '', 60),
        aria: clip(root.getAttribute('aria-label') || '', 60),
        name: root.getAttribute('name') || inp?.getAttribute('name') || '',
        id: root.id || inp?.id || '',
        autocomplete: '',
        disabled: false,
        readonly: false,
      })
    })

    // 2. 原生控件
    document.querySelectorAll('input,textarea,select').forEach(el => {
      const tagName = el.tagName.toLowerCase()
      const type = (el.getAttribute('type') || (tagName === 'input' ? 'text' : tagName)).toLowerCase()
      if (tagName === 'input' && ['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) return
      if (el.closest('.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select')) return
      if (tagName === 'input' && type === 'file') {
        controls.push({ idx: tag(el), kind: 'file', type: 'file', label: labelFor(el), disabled: !!el.disabled })
        return
      }
      if (!visible(el)) return
      const base = {
        idx: tag(el),
        kind: tagName === 'select' ? 'select' : (type === 'radio' || type === 'checkbox' ? type : 'text'),
        type,
        label: labelFor(el),
        placeholder: clip(el.getAttribute('placeholder'), 60),
        aria: clip(el.getAttribute('aria-label'), 60),
        name: el.getAttribute('name') || '',
        id: el.id || '',
        autocomplete: el.getAttribute('autocomplete') || '',
        disabled: !!el.disabled,
        readonly: !!el.readOnly,
      }
      if (tagName === 'select') {
        base.options = Array.from(el.options).map(o => ({ value: o.value || '', text: clip(o.text || '', 60) }))
      } else if (type === 'radio') {
        const wrap = el.closest('label')
        base.option_text = clip((wrap ? textOf(wrap) : textOf(el.nextElementSibling)) || el.value, 40)
        base.value = el.value || ''
      }
      controls.push(base)
    })

    return controls
  }

  function setNativeValue(el, value) {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
    el.focus()
    el.dispatchEvent(new FocusEvent('focus', { bubbles: true }))
    if (setter) setter.call(el, value)
    else el.value = value
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.dispatchEvent(new Event('change', { bubbles: true }))
    el.dispatchEvent(new FocusEvent('blur', { bubbles: true }))
  }

  async function applyPlan(plans) {
    let filled = 0
    let failed = 0
    for (const item of plans) {
      const el = document.querySelector(`[${ATTR}="${item.idx}"]`)
      if (!el) { failed++; continue }
      try {
        if (item.kind === 'radio') {
          const wrap = el.closest('label') || el
          wrap.click()
          filled++
        } else if (item.kind === 'select') {
          const val = String(item.value || '')
          const opt = Array.from(el.options).find(o => o.text.trim() === val || o.value === val || o.text.includes(val))
          if (opt) {
            el.value = opt.value
            el.dispatchEvent(new Event('change', { bubbles: true }))
            filled++
          } else {
            failed++
          }
        } else if (item.kind === 'custom_select') {
          el.scrollIntoView({ block: 'center' })
          el.click()
          await sleep(220)
          const target = String(item.value || '').trim().toLowerCase()
          const opts = Array.from(document.querySelectorAll(OPTION_SEL)).filter(visible)
          const hit = opts.find(o => textOf(o).toLowerCase() === target)
            || opts.find(o => textOf(o).toLowerCase().includes(target))
            || opts.find(o => target.includes(textOf(o).toLowerCase()) && textOf(o).length >= 2)
          if (hit) {
            hit.click()
            await sleep(120)
            filled++
          } else {
            document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
            failed++
          }
        } else {
          el.scrollIntoView({ block: 'center' })
          setNativeValue(el, String(item.value || ''))
          filled++
        }
      } catch {
        failed++
      }
    }
    return { filled, failed }
  }

  // 页内轻提示（仅顶层窗口渲染，Shadow DOM 隔离）
  let toastTimer = null
  function showToast(text, isErr = false) {
    if (window.top !== window) return
    const id = 'ch-ext-toast'
    let host = document.getElementById(id)
    if (!host) {
      host = document.createElement('div')
      host.id = id
      document.documentElement.appendChild(host)
      host.attachShadow({ mode: 'open' })
    }
    const root = host.shadowRoot
    root.textContent = ''
    const box = document.createElement('div')
    Object.assign(box.style, {
      position: 'fixed', right: '20px', bottom: '20px', zIndex: '2147483647',
      maxWidth: '340px', padding: '10px 14px', borderRadius: '10px',
      background: isErr ? '#991b1b' : '#111827', color: '#fff',
      fontSize: '13px', lineHeight: '1.45', boxShadow: '0 8px 24px rgba(0,0,0,0.22)',
      fontFamily: '-apple-system, "Segoe UI", "Microsoft YaHei", sans-serif',
    })
    box.textContent = text
    root.appendChild(box)
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { host.remove() }, 4500)
  }

  async function runFill(useLlm = true) {
    const controls = scanControls()
    if (!controls.length) {
      return { ok: true, controls: 0, filled: 0, failed: 0, manual: [], rule_count: 0, llm_count: 0 }
    }
    if (window.top === window) showToast(`Career Hub 正在识别 ${controls.length} 个字段…`)
    const res = await chrome.runtime.sendMessage({
      type: 'ch:plan-fill',
      payload: { url: location.href, title: document.title, controls, use_llm: useLlm },
    })
    if (!res?.ok) {
      if (window.top === window) showToast(`填表失败：${res?.error || '无法连接本机 Career Hub'}`, true)
      return { ok: false, error: res?.error || '无法连接本机 Career Hub' }
    }
    const planData = res.data
    const applied = await applyPlan(planData.plans || [])
    const summary = {
      ok: true,
      controls: controls.length,
      filled: applied.filled,
      failed: applied.failed,
      rule_count: planData.rule_count || 0,
      llm_count: planData.llm_count || 0,
      llm_used: !!planData.llm_used,
      manual: planData.manual || [],
      resume_name: planData.resume_name || '',
    }
    if (window.top === window) {
      const aiNote = summary.llm_count ? `（含 AI 映射 ${summary.llm_count} 项）` : ''
      showToast(`已填 ${summary.filled} 项${aiNote}，剩余 ${summary.manual.length} 项请手动核对后自行提交`)
    }
    return summary
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg) return false
    if (msg.type === 'ch:run-fill') {
      runFill(msg.useLlm !== false).then(sendResponse)
      return true
    }
    if (msg.type === 'ch:page-info') {
      if (window.top !== window) return false
      sendResponse({ url: location.href, title: document.title })
      return false
    }
    return false
  })
})()
