// Career Hub 网申助手内容脚本 v1.2：
// 1. 规则 + AI 语义混合填表（支持北森 Phoenix / Moka / AntD / Element：文本、只读下拉框、隐藏式单选、原生下拉）
// 2. DataTransfer 自动上传最新简历 PDF
// 3. AI 框选补填（拖拽画框，仅对该区域空白字段走 AI 语义映射）
// 4. 页内常驻悬浮信息抽屉（仅点 × 关闭，点外部绝不关闭；支持逐字段点填、回写手动补填的新信息到资料库、登记已投递）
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
  const CUSTOM_SELECT_SEL = [
    '.ant-select', '.el-select', '.arco-select', '.ivu-select', '.phoenix-select',
    '[role="combobox"]', '[class*="select-selector"]', '[class*="Select-control"]',
  ].join(',')
  const OPTION_SEL = [
    '.ant-select-item-option', '.el-select-dropdown__item', '.arco-select-option',
    '.ivu-select-item', '.phoenix-select-dropdown-menu-item', '[class*="select-item"]',
    '[class*="dropdown-item"]', '[class*="option-item"]', '[class*="select-option"]',
    '[role="option"]', '.ant-cascader-menu-item',
    '[class*="dropdown"] li', '[class*="popper"] li', '[class*="popup"] li', '[class*="select-list"] li',
  ].join(',')

  const clean = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim()
  const clip = (s, n) => { const t = clean(s); return t.length > n ? t.slice(0, n) : t }
  const textOf = (el) => clean(el ? (el.innerText || el.textContent || '') : '')
  const sleep = (ms) => new Promise(r => setTimeout(r, ms))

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

  const radioVisible = (el) => {
    if (visible(el)) return true
    const wrap = el.closest('label, .ant-radio-wrapper, .el-radio, .phoenix-radio, [class*="radio"]') || el.parentElement
    return visible(wrap)
  }

  const inRect = (el, box) => {
    if (!box) return true
    const target = visible(el) ? el : (el.closest('label') || el.parentElement || el)
    const r = target.getBoundingClientRect()
    const cx = r.left + r.width / 2
    const cy = r.top + r.height / 2
    return cx >= box.left && cx <= box.right && cy >= box.top && cy <= box.bottom
  }

  const hasField = (el) => !!(el && el.querySelector && el.querySelector('input:not([type=hidden]),textarea,select'))

  const isBadLabel = (t, ownVal = '') => {
    if (!t || t.length > 40) return true
    if (ownVal && clean(t) === clean(ownVal)) return true
    if (/^(请选择|请输入|请填写|输入|选择|点击选择|点击上传|必填|选填|中国大陆|\+?\d{2,4})$/.test(t)) return true
    if (/^\d{4}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?$/.test(t)) return true
    if (/^\d+(?:\.\d+)?$/.test(t)) return true
    return false
  }

  const dedicatedLabel = (box, excludeEl, ownVal = '') => {
    if (!box || !box.querySelectorAll) return ''
    for (const n of box.querySelectorAll(LABEL_SEL)) {
      if (excludeEl && (n === excludeEl || n.contains(excludeEl))) continue
      if (n.querySelector('input,textarea,select')) continue
      // 跳过下拉框/日期框内部用来显示「已选值」的节点（避免把「本科」「2020-09」误当成字段名）
      if (n.closest('[class*="selection"],[class*="selected"],[class*="select-value"],[class*="picker-input"],[class*="placeholder"]')) continue
      const t = clip(textOf(n).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 40)
      if (!isBadLabel(t, ownVal)) return t
    }
    return ''
  }

  const findVisualLabel = (el, ownVal = '') => {
    const er = el.getBoundingClientRect()
    if (!er.width && !er.height) return ''
    // 向上找包含当前控件且不超过 600px 宽的局部容器，寻找视觉上紧贴在正上方或正左侧的纯文本标签
    let scope = el.parentElement
    for (let d = 0; scope && d < 6; d++, scope = scope.parentElement) {
      const sr = scope.getBoundingClientRect()
      if (sr.height > 260) break
      const candidates = scope.querySelectorAll('label,span,div,p,dt,th,legend,h3,h4,h5')
      let best = null
      let bestDist = Infinity
      for (const n of candidates) {
        if (n === el || n.contains(el) || el.contains(n)) continue
        if (n.querySelector('input,textarea,select')) continue
        if (n.children.length > 2) continue
        if (n.closest('[class*="selection"],[class*="selected"],[class*="select-value"],[class*="picker-input"]')) continue
        const t = clip(textOf(n).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 32)
        if (isBadLabel(t, ownVal)) continue
        const nr = n.getBoundingClientRect()
        if (nr.width < 4 || nr.height < 6 || nr.height > 44) continue
        // 正上方（底边在控件顶边上方 0~52px 且水平有交集）
        const aboveGap = er.top - nr.bottom
        const hOverlap = Math.min(er.right, nr.right) - Math.max(er.left, nr.left)
        if (aboveGap >= -4 && aboveGap <= 52 && (hOverlap > -20 || Math.abs(nr.left - er.left) < 40)) {
          const dist = Math.abs(aboveGap) + Math.abs(nr.left - er.left) * 0.2
          if (dist < bestDist) { bestDist = dist; best = t }
          continue
        }
        // 正左侧（右边在控件左边 0~160px 且垂直中心接近）
        const leftGap = er.left - nr.right
        const vDiff = Math.abs((nr.top + nr.height / 2) - (er.top + er.height / 2))
        if (leftGap >= -4 && leftGap <= 160 && vDiff <= 22) {
          const dist = leftGap + vDiff * 2
          if (dist < bestDist) { bestDist = dist; best = t }
        }
      }
      if (best) return best
    }
    return ''
  }

  const labelFor = (el) => {
    const ownVal = (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) ? clean(el.value) : textOf(el)
    const aria = clip(el.getAttribute('aria-label'), 40)
    if (!isBadLabel(aria, ownVal)) return aria
    if (el.id) {
      try {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`)
        if (l) {
          const t = clip(textOf(l).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 40)
          if (!isBadLabel(t, ownVal)) return t
        }
      } catch {}
    }
    let node = el.parentElement
    for (let d = 0; node && d < 7; d++, node = node.parentElement) {
      if (node.matches && node.matches(CONTAINER_SEL)) {
        const t = dedicatedLabel(node, el, ownVal)
        if (t) return t
        break
      }
    }
    let cur = el
    for (let up = 0; cur && up < 4; up++, cur = cur.parentElement) {
      let prev = cur.previousElementSibling
      for (let i = 0; prev && i < 2; i++, prev = prev.previousElementSibling) {
        if (!hasField(prev) && !prev.closest('[class*="selection"],[class*="selected"]')) {
          const t = clip(textOf(prev).replace(/^[*＊\s]+|[*＊:：\s]+$/g, ''), 40)
          if (!isBadLabel(t, ownVal)) return t
        }
      }
    }
    return findVisualLabel(el, ownVal)
  }

  const looksLikeDropdownInput = (el) => {
    if (!el || el.tagName.toLowerCase() !== 'input') return false
    const ph = (el.getAttribute('placeholder') || '').toLowerCase()
    const cls = `${el.className || ''} ${el.parentElement?.className || ''}`.toLowerCase()
    if (/请选择|select|choose/.test(ph)) return true
    if (el.readOnly && /select|dropdown|picker|cascader|combo/.test(cls)) return true
    if (el.getAttribute('aria-haspopup') === 'listbox' || el.getAttribute('role') === 'combobox') return true
    return false
  }

  function scanControls(filterBox = null, onlyEmpty = false) {
    document.querySelectorAll(`[${ATTR}]`).forEach(el => el.removeAttribute(ATTR))
    const controls = []
    let idx = 0
    const tag = (el) => { const i = idx++; el.setAttribute(ATTR, String(i)); return i }

    const customRoots = []
    document.querySelectorAll(CUSTOM_SELECT_SEL).forEach(el => {
      if (el.closest('#ch-ext-drawer-host')) return
      if (el.tagName === 'INPUT' || el.tagName === 'SELECT' || !visible(el) || !inRect(el, filterBox)) return
      const outer = el.closest('.ant-select,.el-select,.arco-select,.ivu-select,.phoenix-select')
      const root = outer || el
      if (customRoots.some(r => r === root || r.contains(root) || root.contains(r))) return
      if (root.querySelector('select')) return
      const cls = String(root.className || '')
      if (/disabled/.test(cls) || root.getAttribute('aria-disabled') === 'true') return
      customRoots.push(root)
      const inp = root.querySelector('input')
      const curVal = clip(textOf(root) || inp?.value || '', 60)
      if (onlyEmpty && curVal && !/^(请选择|select)/i.test(curVal)) return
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
      if (customRoots.some(r => r.contains(el))) return
      if (tagName === 'input' && type === 'file') {
        if (!filterBox || inRect(el, filterBox)) {
          controls.push({ idx: tag(el), kind: 'file', type: 'file', label: labelFor(el), disabled: !!el.disabled })
        }
        return
      }
      const isVis = type === 'radio' ? radioVisible(el) : visible(el)
      if (!isVis || !inRect(el, filterBox)) return
      const isDropdownInput = tagName === 'input' && type === 'text' && looksLikeDropdownInput(el)
      if (onlyEmpty && tagName !== 'select' && type !== 'radio' && type !== 'checkbox' && clean(el.value)) return
      const kind = tagName === 'select'
        ? 'select'
        : (type === 'radio' || type === 'checkbox'
          ? type
          : (isDropdownInput ? 'custom_select' : 'text'))
      const base = {
        idx: tag(el),
        kind,
        type,
        label: labelFor(el),
        placeholder: clip(el.getAttribute('placeholder'), 60),
        aria: clip(el.getAttribute('aria-label'), 60),
        name: el.getAttribute('name') || '',
        id: el.id || '',
        autocomplete: el.getAttribute('autocomplete') || '',
        disabled: !!el.disabled,
        readonly: isDropdownInput ? false : !!el.readOnly,
      }
      if (tagName === 'select') {
        base.options = Array.from(el.options).map(o => ({ value: o.value || '', text: clip(o.text || '', 60) }))
      } else if (type === 'radio') {
        const wrap = el.closest('label, .ant-radio-wrapper, .el-radio, .phoenix-radio')
        base.option_text = clip((wrap ? textOf(wrap) : textOf(el.nextElementSibling)) || el.value, 40)
        base.value = el.value || ''
      }
      controls.push(base)
    })

    return controls
  }

  // 扫描当前页面所有「已填写」的字段，供回写补充到 Career Hub 资料库
  function scanFilledValues() {
    const seen = new Set()
    const out = []
    const add = (label, value) => {
      const l = clean(label).replace(/^[*＊]+|[*＊:：]+$/g, '').trim()
      const v = clean(value)
      if (!v || v.length > 260) return
      if (isBadLabel(l, v)) return
      if (/^(请选择|请输入|请填写|是|否|同意)$/.test(v)) return
      const key = `${l}::${v}`
      if (seen.has(key)) return
      seen.add(key)
      out.push({ label: l, value: v })
    }

    document.querySelectorAll('input,textarea,select').forEach(el => {
      if (el.closest('#ch-ext-drawer-host')) return
      const tag = el.tagName.toLowerCase()
      const type = (el.getAttribute('type') || 'text').toLowerCase()
      if (tag === 'input' && ['hidden', 'submit', 'button', 'reset', 'image', 'password', 'file', 'checkbox'].includes(type)) return
      if (type === 'radio') {
        if (!el.checked) return
        const wrap = el.closest('label, .ant-radio-wrapper, .el-radio, .phoenix-radio')
        const opt = wrap ? textOf(wrap) : el.value
        add(labelFor(el), opt)
        return
      }
      if (!visible(el)) return
      if (tag === 'select') {
        const opt = el.options[el.selectedIndex]
        if (opt && opt.value) add(labelFor(el), opt.text)
      } else if (clean(el.value)) {
        const ph = clean(el.getAttribute('placeholder') || '').replace(/^(?:请输入|请选择|请填写)/, '').trim()
        add(labelFor(el) || ph || el.name, el.value)
      }
    })

    document.querySelectorAll(CUSTOM_SELECT_SEL).forEach(el => {
      if (el.closest('#ch-ext-drawer-host') || !visible(el)) return
      const lbl = labelFor(el)
      const val = textOf(el)
      if (lbl && val && val !== lbl) add(lbl, val)
    })

    return out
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

  function findMatchingOption(targetLower) {
    const opts = Array.from(document.querySelectorAll(OPTION_SEL)).filter(o => {
      if (!visible(o) || o.closest('#ch-ext-drawer-host')) return false
      const t = textOf(o)
      return t.length > 0 && t.length <= 50
    })
    return opts.find(o => textOf(o).toLowerCase() === targetLower)
      || opts.find(o => textOf(o).toLowerCase().includes(targetLower))
      || opts.find(o => targetLower.includes(textOf(o).toLowerCase()) && textOf(o).length >= 2)
      || null
  }

  async function applyPlan(plans) {
    let filled = 0
    let failed = 0
    for (const item of plans) {
      const el = document.querySelector(`[${ATTR}="${item.idx}"]`)
      if (!el) { failed++; continue }
      try {
        if (item.kind === 'radio') {
          const wrap = el.closest('label, .ant-radio-wrapper, .el-radio, .phoenix-radio') || el
          wrap.scrollIntoView({ block: 'center' })
          wrap.click()
          if (el instanceof HTMLInputElement && !el.checked) {
            el.checked = true
            el.dispatchEvent(new Event('change', { bubbles: true }))
          }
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
          // 触发 mousedown + click（部分 React/北森下拉监听 mousedown）
          el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
          el.click()
          const innerInp = el.tagName === 'INPUT' ? el : el.querySelector('input')
          if (innerInp && innerInp !== el) {
            innerInp.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
            innerInp.click()
          }
          await sleep(280)
          const target = String(item.value || '').trim().toLowerCase()
          let hit = findMatchingOption(target)
          if (!hit && innerInp && !innerInp.readOnly) {
            // 搜索型下拉：输入关键字触发过滤选项
            setNativeValue(innerInp, String(item.value || '').slice(0, 20))
            await sleep(380)
            hit = findMatchingOption(target)
          }
          if (hit) {
            hit.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
            hit.click()
            await sleep(140)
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
      zIndex: '2147483647', maxWidth: '440px', padding: '9px 16px', borderRadius: '999px',
      background: isErr ? '#991b1b' : '#0f172a', color: '#fff',
      fontSize: '12.5px', lineHeight: '1.4', boxShadow: '0 8px 24px rgba(0,0,0,0.25)',
      fontFamily: '-apple-system, "Segoe UI", "Microsoft YaHei", sans-serif',
    })
    box.textContent = text
    root.appendChild(box)
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => { host.remove() }, 4200)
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
      const heading = Array.from(document.querySelectorAll('h1,h2,h3,h4,legend,.title,[class*="title"]'))
        .filter(el => visible(el) && inRect(el, box))
        .map(el => textOf(el)).filter(Boolean).slice(0, 3).join(' / ')
      await runFill({ useLlm: true, includePdf: false, filterBox: box, onlyEmpty: true, sectionHint: heading })
    })
  }

  // ---- 页内常驻悬浮信息抽屉（仅点击 × 关闭，点击外部绝不关闭） ----
  let drawerOpen = false
  let drawerTab = 'basic'
  let bundleCache = null
  let learnItems = []

  async function refreshBundle() {
    const res = await chrome.runtime.sendMessage({ type: 'ch:bundle' })
    if (res?.ok) bundleCache = res.data
  }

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
    if (drawerOpen && !bundleCache) await refreshBundle()
    renderDrawer(host.shadowRoot)
  }

  function renderDrawer(root) {
    root.textContent = ''
    const style = document.createElement('style')
    style.textContent = `
      * { box-sizing: border-box; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
      .handle {
        position: fixed; right: 0; top: 42%; z-index: 2147483645;
        background: #2563eb; color: #fff; border: 0; border-radius: 10px 0 0 10px;
        padding: 10px 8px; cursor: pointer; font-size: 12px; font-weight: 600;
        writing-mode: vertical-rl; letter-spacing: 2px;
        box-shadow: -3px 4px 16px rgba(37,99,235,0.32);
      }
      .handle:hover { background: #1d4ed8; }
      .panel {
        position: fixed; right: 12px; top: 56px; bottom: 20px; width: 332px; z-index: 2147483645;
        background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px;
        box-shadow: 0 14px 36px rgba(15,23,42,0.22); display: flex; flex-direction: column; overflow: hidden;
        color: #0f172a; font-size: 12.5px;
      }
      .head {
        display: flex; align-items: center; justify-content: space-between;
        padding: 10px 12px; background: #0f172a; color: #fff;
      }
      .head strong { font-size: 13px; }
      .xbtn {
        border: 0; background: rgba(255,255,255,0.12); color: #fff; cursor: pointer;
        font-size: 12px; padding: 3px 9px; border-radius: 6px;
      }
      .xbtn:hover { background: rgba(255,255,255,0.24); }
      .actions { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; padding: 8px 10px; background: #f8fafc; border-bottom: 1px solid #e2e8f0; }
      .abtn {
        padding: 6px 4px; border-radius: 7px; border: 1px solid #cbd5e1; background: #fff;
        color: #0f172a; font-size: 11.5px; font-weight: 600; cursor: pointer;
      }
      .abtn.pri { background: #2563eb; border-color: #2563eb; color: #fff; }
      .abtn:hover { filter: brightness(0.96); }
      .tabs { display: flex; border-bottom: 1px solid #e2e8f0; background: #fff; }
      .tab {
        flex: 1; border: 0; background: transparent; padding: 8px 2px; cursor: pointer;
        font-size: 11.5px; font-weight: 600; color: #64748b; border-bottom: 2px solid transparent;
      }
      .tab.on { color: #2563eb; border-bottom-color: #2563eb; }
      .body { flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 7px; }
      .item {
        padding: 7px 9px; border: 1px solid #e2e8f0; border-radius: 8px; background: #f8fafc;
        cursor: pointer; text-align: left; transition: border-color .12s;
      }
      .item:hover { border-color: #2563eb; background: #eff6ff; }
      .learn-row {
        display: flex; align-items: flex-start; gap: 7px; padding: 7px 9px;
        border: 1px solid #e2e8f0; border-radius: 8px; background: #f8fafc;
      }
      .lbl { font-size: 11px; color: #64748b; margin-bottom: 2px; }
      .val { font-size: 12px; color: #0f172a; word-break: break-word; white-space: pre-wrap; max-height: 78px; overflow: hidden; }
      .sec-title { font-size: 11.5px; font-weight: 700; color: #2563eb; margin: 4px 0 2px; }
      .tip { font-size: 11px; color: #64748b; padding: 2px; line-height: 1.45; }
      .inp { width: 100%; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 12px; margin-bottom: 6px; }
    `
    root.appendChild(style)

    if (!drawerOpen) {
      const btn = document.createElement('button')
      btn.className = 'handle'
      btn.textContent = '⚡ 网申助手'
      btn.title = '展开 Career Hub 悬浮窗（Alt+W），展开后仅点「关闭」才会收起'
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
    closeBtn.textContent = '关闭 ×'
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
    bBox.onclick = () => startBoxSelect()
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
    for (const [id, label] of [['basic', '基本信息'], ['resume', '简历经历'], ['learn', '💾 回写补全'], ['reg', '登记投递']]) {
      const t = document.createElement('button')
      t.className = `tab ${drawerTab === id ? 'on' : ''}`
      t.textContent = label
      t.onclick = () => {
        drawerTab = id
        if (id === 'learn') {
          const existingVals = new Set((bundleCache?.basic_items || []).map(x => clean(x.value)))
          learnItems = scanFilledValues().map(f => ({ ...f, checked: !existingVals.has(clean(f.value)) }))
        }
        renderDrawer(root)
      }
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
      hint.textContent = '浮窗保持常驻（仅点右上角关闭）。先点中网页输入框，再点下方卡片即可直接写入并复制：'
      body.appendChild(hint)
      for (const it of (bundleCache.basic_items || [])) {
        const card = document.createElement('button')
        card.className = 'item'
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
    } else if (drawerTab === 'learn') {
      const hint = document.createElement('div')
      hint.className = 'tip'
      hint.textContent = '手动填完表单后，勾选下面新增的信息回写到 Career Hub 资料库，下次投递就会自动填写：'
      body.appendChild(hint)

      const rescanBtn = document.createElement('button')
      rescanBtn.className = 'abtn'
      rescanBtn.style.width = '100%'
      rescanBtn.textContent = '↻ 重新扫描当前页已填字段'
      rescanBtn.onclick = () => {
        const existingVals = new Set((bundleCache?.basic_items || []).map(x => clean(x.value)))
        learnItems = scanFilledValues().map(f => ({ ...f, checked: !existingVals.has(clean(f.value)) }))
        renderDrawer(root)
      }
      body.appendChild(rescanBtn)

      if (!learnItems.length) {
        const empty = document.createElement('div')
        empty.className = 'tip'
        empty.textContent = '当前页暂未扫描到已填写的字段。你先在网页表单里补填完，再点上方「重新扫描」。'
        body.appendChild(empty)
      } else {
        for (const item of learnItems) {
          const row = document.createElement('label')
          row.className = 'learn-row'
          const cb = document.createElement('input')
          cb.type = 'checkbox'
          cb.checked = !!item.checked
          cb.onchange = () => { item.checked = cb.checked }
          const info = document.createElement('div')
          info.style.flex = '1'
          const lInp = document.createElement('input')
          lInp.type = 'text'
          lInp.value = item.label
          lInp.style.cssText = 'width:100%;border:0;border-bottom:1px dashed #cbd5e1;background:transparent;font-size:11px;color:#475569;padding:1px 0;margin-bottom:3px;outline:none;'
          lInp.title = '可点击修改字段名'
          lInp.oninput = () => { item.label = lInp.value }
          const v = document.createElement('div')
          v.className = 'val'
          v.textContent = item.value
          info.append(lInp, v)
          row.append(cb, info)
          body.appendChild(row)
        }
        const saveBtn = document.createElement('button')
        saveBtn.className = 'abtn pri'
        saveBtn.style.width = '100%'
        saveBtn.style.padding = '8px'
        saveBtn.textContent = '💾 保存勾选字段到 Career Hub 资料库'
        saveBtn.onclick = async () => {
          const picked = learnItems.filter(x => x.checked).map(x => ({ label: x.label, value: x.value }))
          if (!picked.length) {
            showToast('请至少勾选 1 个要补充保存的字段', true)
            return
          }
          const res = await chrome.runtime.sendMessage({
            type: 'ch:learn-profile',
            payload: { fields: picked, overwrite: false },
          })
          if (res?.ok) {
            await refreshBundle()
            showToast(`✓ 已补充保存 ${res.data.total_saved} 项到 Career Hub 资料库，下次将自动填写`)
            drawerTab = 'basic'
            renderDrawer(root)
          } else {
            showToast(`保存失败：${res?.error || '未知错误'}`, true)
          }
        }
        body.appendChild(saveBtn)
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
