// Career Hub 网申助手内容脚本 v1.1：
// 1. 规则 + AI 语义混合自动填表（支持北森 Phoenix / Moka / AntD / Element / 原生表单）
// 2. DataTransfer 自动上传最新简历 PDF（直连本机 Career Hub）
// 3. AI 框选补填（拖拽画框，仅对该区域空白字段走 AI 语义映射）
// 4. 页内信息浮窗（Shadow DOM 隔离，逐字段点击直接写入当前聚焦框并复制，一键登记投递）
(() => {
  if (window.__chExtLoaded) return
  window.__chExtLoaded = true

  const IS_TOP = window.top === window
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

  // 记录用户最近一次聚焦的可编辑控件，供浮窗点击直接写入
  let lastEditable = null
  document.addEventListener('focusin', (e) => {
    const t = e.target
    if (!t || !(t instanceof HTMLElement)) return
    if (t.id === 'ch-ext-drawer-host' || t.closest('#ch-ext-drawer-host')) return
    const tag = t.tagName.toLowerCase()
    if (tag === 'textarea' || t.isContentEditable || (tag === 'input' && !['hidden', 'file', 'submit', 'button', 'checkbox', 'radio'].includes((t.type || 'text').toLowerCase()))) {
      lastEditable = t
    }
  }, true)

  const visible = (el) => {
    if (!el || !el.isConnected) return false
    const st = window.getComputedStyle(el)
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false
    const r = el.getBoundingClientRect()
    return r.width > 1 && r.height > 1
  }

  const inRect = (el, box) => {
    if (!box) return true
    const r = el.getBoundingClientRect()
    const cx = r.left + r.width / 2
    const cy = r.top + r.height / 2
    return cx >= box.left && cx <= box.right && cy >= box.top && cy <= box.bottom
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

  function scanControls(filterBox = null, onlyEmpty = false) {
    document.querySelectorAll(`[${ATTR}]`).forEach(el => el.removeAttribute(ATTR))
    const controls = []
    let idx = 0
    const tag = (el) => { const i = idx++; el.setAttribute(ATTR, String(i)); return i }

    const customRoots = []
    document.querySelectorAll(CUSTOM_SELECT_SEL).forEach(el => {
      if (el.tagName === 'INPUT' || el.tagName === 'SELECT' || !visible(el) || !inRect(el, filterBox)) return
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

    document.querySelectorAll('input,textarea,select').forEach(el => {
      if (el.closest('#ch-ext-drawer-host')) return
      const tagName = el.tagName.toLowerCase()
      const type = (el.getAttribute('type') || (tagName === 'input' ? 'text' : tagName)).toLowerCase()
      if (tagName === 'input' && ['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) return
      if (el.closest('.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select')) return
      if (tagName === 'input' && type === 'file') {
        if (!filterBox || inRect(el, filterBox)) {
          controls.push({ idx: tag(el), kind: 'file', type: 'file', label: labelFor(el), disabled: !!el.disabled })
        }
        return
      }
      if (!visible(el) || !inRect(el, filterBox)) return
      if (onlyEmpty && tagName !== 'select' && type !== 'radio' && type !== 'checkbox' && clean(el.value)) return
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
    if (el.isContentEditable) {
      el.focus()
      el.textContent = value
      el.dispatchEvent(new Event('input', { bubbles: true }))
      el.dispatchEvent(new Event('change', { bubbles: true }))
      return
    }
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

  async function uploadResumePdf() {
    const fileInputs = Array.from(document.querySelectorAll('input[type="file"]')).filter(el => !el.disabled)
    if (!fileInputs.length) return { ok: false, error: '当前页面未找到文件上传控件' }
    // 优先选带「简历 / resume / cv / 附件」语义或 accept 含 pdf 的 file input
    let target = fileInputs[0]
    let bestScore = -1
    for (const el of fileInputs) {
      const hint = `${labelFor(el)} ${el.accept || ''} ${el.name || ''} ${el.id || ''}`.toLowerCase()
      let score = 0
      if (/简历|resume|cv|附件/.test(hint)) score += 3
      if (/pdf/.test(hint)) score += 2
      if (score > bestScore) { bestScore = score; target = el }
    }
    const res = await chrome.runtime.sendMessage({ type: 'ch:resume-pdf' })
    if (!res?.ok || !res.data?.base64) {
      return { ok: false, error: res?.error || '未找到可上传的简历 PDF' }
    }
    const bin = atob(res.data.base64)
    const bytes = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
    const file = new File([bytes], res.data.filename || 'resume.pdf', { type: 'application/pdf' })
    const dt = new DataTransfer()
    dt.items.add(file)
    target.files = dt.files
    target.dispatchEvent(new Event('input', { bubbles: true }))
    target.dispatchEvent(new Event('change', { bubbles: true }))
    return { ok: true, filename: file.name }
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

  // 页内轻提示
  let toastTimer = null
  function showToast(text, isErr = false) {
    if (!IS_TOP) return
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
      position: 'fixed', left: '50%', bottom: '24px', transform: 'translateX(-50%)',
      zIndex: '2147483647', maxWidth: '420px', padding: '9px 16px', borderRadius: '999px',
      background: isErr ? '#991b1b' : '#0f172a', color: '#fff',
      fontSize: '12.5px', lineHeight: '1.4', boxShadow: '0 8px 24px rgba(0,0,0,0.25)',
      fontFamily: '-apple-system, "Segoe UI", "Microsoft YaHei", sans-serif',
    })
    box.textContent = text
    root.appendChild(box)
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { host.remove() }, 4000)
  }

  async function copyText(val) {
    try {
      await navigator.clipboard.writeText(val)
    } catch {
      const ta = document.createElement('textarea')
      ta.value = val
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      ta.remove()
    }
  }

  async function fillOrCopy(value, label) {
    await copyText(value)
    if (lastEditable && lastEditable.isConnected && visible(lastEditable)) {
      try {
        setNativeValue(lastEditable, value)
        showToast(`✓ 已填入「${label}」并复制到剪贴板`)
        return
      } catch {}
    }
    showToast(`✓ 已复制「${label}」（先点中目标输入框再点即可直接写入）`)
  }

  async function runFill({ useLlm = true, includePdf = true, filterBox = null, onlyEmpty = false, sectionHint = '' } = {}) {
    const controls = scanControls(filterBox, onlyEmpty)
    if (!controls.length) {
      if (IS_TOP) showToast(filterBox ? '框选区域内没有发现空白表单字段' : '当前页未检测到表单控件', true)
      return { ok: true, controls: 0, filled: 0, failed: 0, manual: [], rule_count: 0, llm_count: 0 }
    }
    if (IS_TOP) showToast(`Career Hub 正在识别 ${controls.length} 个字段…`)
    const res = await chrome.runtime.sendMessage({
      type: 'ch:plan-fill',
      payload: { url: location.href, title: document.title, controls, use_llm: useLlm, section_hint: sectionHint },
    })
    if (!res?.ok) {
      if (IS_TOP) showToast(`填表失败：${res?.error || '无法连接本机 Career Hub'}`, true)
      return { ok: false, error: res?.error || '无法连接本机 Career Hub' }
    }
    const planData = res.data
    const applied = await applyPlan(planData.plans || [])
    let pdfName = ''
    if (includePdf && !filterBox) {
      const hasFile = controls.some(c => c.kind === 'file')
      if (hasFile) {
        const up = await uploadResumePdf()
        if (up.ok) {
          pdfName = up.filename
          applied.filled += 1
        }
      }
    }
    const summary = {
      ok: true,
      controls: controls.length,
      filled: applied.filled,
      failed: applied.failed,
      rule_count: planData.rule_count || 0,
      llm_count: planData.llm_count || 0,
      llm_used: !!planData.llm_used,
      manual: planData.manual || [],
      resume_name: pdfName || planData.resume_name || '',
    }
    if (IS_TOP) {
      const parts = [`已填 ${summary.filled} 项`]
      if (summary.llm_count) parts.push(`含 AI ${summary.llm_count} 项`)
      if (pdfName) parts.push(`已传 ${pdfName}`)
      showToast(`${parts.join(' · ')}，请核对后自行提交`)
    }
    return summary
  }

  // ---- AI 框选补填模式 ----
  function startBoxSelect() {
    if (!IS_TOP) return
    const overlayId = 'ch-ext-box-overlay'
    document.getElementById(overlayId)?.remove()
    const ov = document.createElement('div')
    ov.id = overlayId
    Object.assign(ov.style, {
      position: 'fixed', inset: '0', zIndex: '2147483646',
      cursor: 'crosshair', background: 'rgba(37, 99, 235, 0.06)',
    })
    const tip = document.createElement('div')
    Object.assign(tip.style, {
      position: 'fixed', top: '16px', left: '50%', transform: 'translateX(-50%)',
      background: '#1e293b', color: '#fff', padding: '7px 14px', borderRadius: '999px',
      fontSize: '12.5px', fontFamily: '-apple-system, "Segoe UI", "Microsoft YaHei", sans-serif',
      boxShadow: '0 4px 16px rgba(0,0,0,0.2)',
    })
    tip.textContent = '按住鼠标左键框选要补填的表单区域（按 Esc 取消）'
    ov.appendChild(tip)

    const rectEl = document.createElement('div')
    Object.assign(rectEl.style, {
      position: 'fixed', border: '2px solid #2563eb', background: 'rgba(37, 99, 235, 0.14)',
      borderRadius: '4px', display: 'none', pointerEvents: 'none',
    })
    ov.appendChild(rectEl)
    document.documentElement.appendChild(ov)

    let sx = 0, sy = 0, drawing = false
    const cleanup = () => {
      document.removeEventListener('keydown', onEsc, true)
      ov.remove()
    }
    const onEsc = (e) => { if (e.key === 'Escape') cleanup() }
    document.addEventListener('keydown', onEsc, true)

    ov.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return
      drawing = true
      sx = e.clientX
      sy = e.clientY
      rectEl.style.display = 'block'
      rectEl.style.left = `${sx}px`
      rectEl.style.top = `${sy}px`
      rectEl.style.width = '0px'
      rectEl.style.height = '0px'
    })
    ov.addEventListener('mousemove', (e) => {
      if (!drawing) return
      const l = Math.min(sx, e.clientX), t = Math.min(sy, e.clientY)
      const w = Math.abs(e.clientX - sx), h = Math.abs(e.clientY - sy)
      rectEl.style.left = `${l}px`
      rectEl.style.top = `${t}px`
      rectEl.style.width = `${w}px`
      rectEl.style.height = `${h}px`
    })
    ov.addEventListener('mouseup', async (e) => {
      if (!drawing) return
      drawing = false
      const box = {
        left: Math.min(sx, e.clientX), right: Math.max(sx, e.clientX),
        top: Math.min(sy, e.clientY), bottom: Math.max(sy, e.clientY),
      }
      cleanup()
      if (box.right - box.left < 20 || box.bottom - box.top < 20) return
      // 提取框内标题上下文给 AI
      const heading = Array.from(document.querySelectorAll('h1,h2,h3,h4,legend,.title,[class*="title"]'))
        .filter(el => visible(el) && inRect(el, box))
        .map(el => textOf(el)).filter(Boolean).slice(0, 3).join(' / ')
      await runFill({ useLlm: true, includePdf: false, filterBox: box, onlyEmpty: true, sectionHint: heading })
    })
  }

  // ---- 页内悬浮信息抽屉（仅顶层窗口） ----
  let drawerOpen = false
  let drawerTab = 'basic'
  let bundleCache = null

  async function ensureDrawer(openNow = false) {
    if (!IS_TOP) return
    const hostId = 'ch-ext-drawer-host'
    let host = document.getElementById(hostId)
    if (!host) {
      host = document.createElement('div')
      host.id = hostId
      document.documentElement.appendChild(host)
      host.attachShadow({ mode: 'open' })
    }
    if (openNow) drawerOpen = true
    if (drawerOpen && !bundleCache) {
      const res = await chrome.runtime.sendMessage({ type: 'ch:bundle' })
      if (res?.ok) bundleCache = res.data
    }
    renderDrawer(host.shadowRoot)
  }

  function renderDrawer(root) {
    root.textContent = ''
    const style = document.createElement('style')
    style.textContent = `
      * { box-sizing: border-box; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
      .handle {
        position: fixed; right: 0; top: 44%; z-index: 2147483645;
        background: #2563eb; color: #fff; border: 0; border-radius: 10px 0 0 10px;
        padding: 10px 8px; cursor: pointer; font-size: 12px; font-weight: 600;
        writing-mode: vertical-rl; letter-spacing: 2px;
        box-shadow: -3px 4px 16px rgba(37,99,235,0.32);
      }
      .handle:hover { background: #1d4ed8; }
      .panel {
        position: fixed; right: 12px; top: 64px; bottom: 24px; width: 320px; z-index: 2147483645;
        background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px;
        box-shadow: 0 14px 36px rgba(15,23,42,0.2); display: flex; flex-direction: column; overflow: hidden;
        color: #0f172a; font-size: 12.5px;
      }
      .head {
        display: flex; align-items: center; justify-content: space-between;
        padding: 10px 12px; background: #0f172a; color: #fff;
      }
      .head strong { font-size: 13px; }
      .xbtn { border: 0; background: transparent; color: #cbd5e1; cursor: pointer; font-size: 16px; }
      .xbtn:hover { color: #fff; }
      .actions { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; padding: 8px 10px; background: #f8fafc; border-bottom: 1px solid #e2e8f0; }
      .abtn {
        padding: 6px 4px; border-radius: 7px; border: 1px solid #cbd5e1; background: #fff;
        color: #0f172a; font-size: 11.5px; font-weight: 600; cursor: pointer;
      }
      .abtn.pri { background: #2563eb; border-color: #2563eb; color: #fff; }
      .abtn:hover { filter: brightness(0.96); }
      .tabs { display: flex; border-bottom: 1px solid #e2e8f0; background: #fff; }
      .tab {
        flex: 1; border: 0; background: transparent; padding: 8px 4px; cursor: pointer;
        font-size: 12px; font-weight: 600; color: #64748b; border-bottom: 2px solid transparent;
      }
      .tab.on { color: #2563eb; border-bottom-color: #2563eb; }
      .body { flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 7px; }
      .item {
        padding: 7px 9px; border: 1px solid #e2e8f0; border-radius: 8px; background: #f8fafc;
        cursor: pointer; text-align: left; transition: border-color .12s;
      }
      .item:hover { border-color: #2563eb; background: #eff6ff; }
      .lbl { font-size: 11px; color: #64748b; margin-bottom: 2px; }
      .val { font-size: 12px; color: #0f172a; word-break: break-word; white-space: pre-wrap; max-height: 78px; overflow: hidden; }
      .sec-title { font-size: 11.5px; font-weight: 700; color: #2563eb; margin: 4px 0 2px; }
      .tip { font-size: 11px; color: #64748b; padding: 4px 2px; }
      .inp { width: 100%; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 12px; margin-bottom: 6px; }
    `
    root.appendChild(style)

    if (!drawerOpen) {
      const btn = document.createElement('button')
      btn.className = 'handle'
      btn.textContent = '⚡ 网申助手'
      btn.title = '展开 Career Hub 信息浮窗（Alt+W）'
      btn.onclick = () => { drawerOpen = true; ensureDrawer(true) }
      root.appendChild(btn)
      return
    }

    const panel = document.createElement('div')
    panel.className = 'panel'

    const head = document.createElement('div')
    head.className = 'head'
    const title = document.createElement('strong')
    title.textContent = 'Career Hub 网申助手'
    const closeBtn = document.createElement('button')
    closeBtn.className = 'xbtn'
    closeBtn.textContent = '×'
    closeBtn.onclick = () => { drawerOpen = false; renderDrawer(root) }
    head.append(title, closeBtn)

    const actions = document.createElement('div')
    actions.className = 'actions'
    const bFill = document.createElement('button')
    bFill.className = 'abtn pri'
    bFill.textContent = '⚡ 一键填表'
    bFill.onclick = () => runFill({ useLlm: true, includePdf: true })
    const bBox = document.createElement('button')
    bBox.className = 'abtn'
    bBox.textContent = '🎯 框选补填'
    bBox.onclick = () => { drawerOpen = false; renderDrawer(root); startBoxSelect() }
    const bPdf = document.createElement('button')
    bPdf.className = 'abtn'
    bPdf.textContent = '📎 传 PDF'
    bPdf.onclick = async () => {
      const up = await uploadResumePdf()
      showToast(up.ok ? `✓ 已上传简历：${up.filename}` : `上传失败：${up.error}`, !up.ok)
    }
    actions.append(bFill, bBox, bPdf)

    const tabs = document.createElement('div')
    tabs.className = 'tabs'
    for (const [id, label] of [['basic', '基本信息'], ['resume', '简历经历'], ['reg', '登记投递']]) {
      const t = document.createElement('button')
      t.className = `tab ${drawerTab === id ? 'on' : ''}`
      t.textContent = label
      t.onclick = () => { drawerTab = id; renderDrawer(root) }
      tabs.appendChild(t)
    }

    const body = document.createElement('div')
    body.className = 'body'

    if (!bundleCache) {
      const p = document.createElement('div')
      p.className = 'tip'
      p.textContent = '未连接到本机 Career Hub（请确认 python run.py tray 正在运行）。'
      body.appendChild(p)
    } else if (drawerTab === 'basic') {
      const hint = document.createElement('div')
      hint.className = 'tip'
      hint.textContent = '先点中网页输入框，再点下方卡片即可直接写入并复制：'
      body.appendChild(hint)
      for (const it of (bundleCache.basic_items || [])) {
        const card = document.createElement('button')
        card.className = 'item'
        card.innerHTML = ''
        const l = document.createElement('div')
        l.className = 'lbl'
        l.textContent = `${it.label} · ${it.group}`
        const v = document.createElement('div')
        v.className = 'val'
        v.textContent = it.value
        card.append(l, v)
        card.onclick = () => fillOrCopy(it.value, it.label)
        body.appendChild(card)
      }
    } else if (drawerTab === 'resume') {
      const hint = document.createElement('div')
      hint.className = 'tip'
      hint.textContent = bundleCache.resume_title
        ? `当前简历：${bundleCache.resume_title} v${bundleCache.resume_version}（点击段落直接写入/复制）`
        : '暂无简历，请先在 Career Hub 创建简历'
      body.appendChild(hint)
      for (const sec of (bundleCache.resume_sections || [])) {
        const st = document.createElement('div')
        st.className = 'sec-title'
        st.textContent = sec.title
        body.appendChild(st)
        for (const it of (sec.items || [])) {
          const card = document.createElement('button')
          card.className = 'item'
          const l = document.createElement('div')
          l.className = 'lbl'
          l.textContent = it.label
          const v = document.createElement('div')
          v.className = 'val'
          v.textContent = it.text
          card.append(l, v)
          card.onclick = () => fillOrCopy(it.text, it.label)
          body.appendChild(card)
        }
      }
    } else {
      const cInp = document.createElement('input')
      cInp.className = 'inp'
      cInp.placeholder = '公司名称（如：字节跳动）'
      const pInp = document.createElement('input')
      pInp.className = 'inp'
      pInp.placeholder = '投递岗位（如：AI应用开发）'
      const parts = document.title.split(/[-_|｜·]/).map(s => s.trim()).filter(Boolean)
      if (parts.length >= 2) { pInp.value = parts[0].slice(0, 30); cInp.value = parts[1].slice(0, 30) }
      const regBtn = document.createElement('button')
      regBtn.className = 'abtn pri'
      regBtn.style.width = '100%'
      regBtn.style.padding = '8px'
      regBtn.textContent = '✓ 登记为已投递到 Career Hub'
      regBtn.onclick = async () => {
        const res = await chrome.runtime.sendMessage({
          type: 'ch:register',
          payload: { company: cInp.value.trim(), position: pInp.value.trim(), url: location.href, channel: '官网' },
        })
        showToast(res?.ok ? '✓ 已登记到 Career Hub 投递追踪' : `登记失败：${res?.error}`, !res?.ok)
      }
      body.append(cInp, pInp, regBtn)
    }

    panel.append(head, actions, tabs, body)
    root.appendChild(panel)
  }

  // 在疑似招聘/表单页自动挂载右侧极简把手（不挡视线）
  if (IS_TOP && /italent|moka|mokahr|zhiye|beisen|jobs\.|careers\.|campus\.|join\.|zhaopin|liepin|lagou|shixiseng|nowcoder|boss|zhipin/i.test(location.href)) {
    setTimeout(() => { ensureDrawer(false) }, 900)
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg) return false
    if (msg.type === 'ch:run-fill') {
      runFill({ useLlm: msg.useLlm !== false, includePdf: msg.includePdf !== false }).then(sendResponse)
      return true
    }
    if (msg.type === 'ch:upload-pdf') {
      uploadResumePdf().then(sendResponse)
      return true
    }
    if (msg.type === 'ch:box-select') {
      startBoxSelect()
      sendResponse({ ok: true })
      return false
    }
    if (msg.type === 'ch:toggle-drawer') {
      drawerOpen = !drawerOpen
      ensureDrawer(drawerOpen).then(() => sendResponse({ ok: true, open: drawerOpen }))
      return true
    }
    return false
  })
})()
