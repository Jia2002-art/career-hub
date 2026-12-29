const statusDot = document.getElementById('statusDot')
const useLlmEl = document.getElementById('useLlm')
const fillBtn = document.getElementById('fillBtn')
const boxBtn = document.getElementById('boxBtn')
const drawerBtn = document.getElementById('drawerBtn')
const pdfBtn = document.getElementById('pdfBtn')
const fillResult = document.getElementById('fillResult')
const resumeTip = document.getElementById('resumeTip')
const companyEl = document.getElementById('company')
const positionEl = document.getElementById('position')
const channelEl = document.getElementById('channel')
const regBtn = document.getElementById('regBtn')
const regMsg = document.getElementById('regMsg')

let currentTab = null

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  currentTab = tab || null
  if (tab?.title) {
    const parts = tab.title.split(/[-_|｜·]/).map(s => s.trim()).filter(Boolean)
    if (parts.length >= 2) {
      positionEl.value = parts[0].slice(0, 30)
      companyEl.value = parts[1].slice(0, 30)
    }
  }

  const res = await chrome.runtime.sendMessage({ type: 'ch:status' })
  if (!res?.ok) {
    statusDot.textContent = '未连接'
    statusDot.className = 'pill err'
    fillBtn.disabled = true
    boxBtn.disabled = true
    pdfBtn.disabled = true
    regBtn.disabled = true
    resumeTip.textContent = '请先启动本机 Career Hub（python run.py tray）'
    return
  }
  const st = res.data
  statusDot.textContent = st.llm_ready ? `已连接 · ${st.llm_model}` : '已连接（仅规则）'
  statusDot.className = 'pill ok'
  if (!st.llm_ready) {
    useLlmEl.checked = false
    useLlmEl.disabled = true
  }
  if (!st.autofill_ready) {
    resumeTip.textContent = '提示：请先点下方「填表资料」填写姓名/手机号/邮箱。'
  } else if (st.resume_name) {
    resumeTip.textContent = `当前默认简历 PDF：${st.resume_name}`
  }
}

fillBtn.addEventListener('click', async () => {
  if (!currentTab?.id) return
  fillBtn.disabled = true
  fillBtn.textContent = '正在识别并填写…'
  fillResult.className = 'result hidden'
  try {
    const res = await chrome.tabs.sendMessage(currentTab.id, {
      type: 'ch:run-fill',
      useLlm: useLlmEl.checked,
      includePdf: true,
    })
    fillResult.classList.remove('hidden')
    if (!res?.ok) {
      fillResult.classList.add('err')
      fillResult.textContent = res?.error || '填表失败，请刷新招聘页后重试'
    } else if (res.controls === 0) {
      fillResult.textContent = '当前页未检测到表单控件，请先进入职位信息填写页。'
    } else {
      const ai = res.llm_count ? `（规则 ${res.rule_count} + AI ${res.llm_count}）` : ''
      const manual = res.manual?.length ? `\n需手动：${res.manual.slice(0, 8).join('、')}` : ''
      fillResult.textContent = `已填 ${res.filled} 项${ai}，失败 ${res.failed} 项。${manual}`
    }
  } catch {
    fillResult.className = 'result err'
    fillResult.textContent = '无法注入当前页面，请刷新该招聘页后再试（系统设置页不支持）。'
  } finally {
    fillBtn.disabled = false
    fillBtn.textContent = '⚡ 一键智能填表 + 传 PDF（Alt+Q）'
  }
})

boxBtn.addEventListener('click', async () => {
  if (!currentTab?.id) return
  try {
    await chrome.tabs.sendMessage(currentTab.id, { type: 'ch:box-select' })
    window.close()
  } catch {
    fillResult.className = 'result err'
    fillResult.classList.remove('hidden')
    fillResult.textContent = '请先刷新当前招聘页后再使用框选补填。'
  }
})

drawerBtn.addEventListener('click', async () => {
  if (!currentTab?.id) return
  try {
    await chrome.tabs.sendMessage(currentTab.id, { type: 'ch:toggle-drawer' })
    window.close()
  } catch {
    fillResult.className = 'result err'
    fillResult.classList.remove('hidden')
    fillResult.textContent = '请先刷新当前招聘页后再打开信息浮窗。'
  }
})

pdfBtn.addEventListener('click', async () => {
  if (!currentTab?.id) return
  pdfBtn.disabled = true
  try {
    const res = await chrome.tabs.sendMessage(currentTab.id, { type: 'ch:upload-pdf' })
    fillResult.classList.remove('hidden')
    if (res?.ok) {
      fillResult.classList.remove('err')
      fillResult.textContent = `✓ 已自动上传简历 PDF：${res.filename}`
    } else {
      fillResult.classList.add('err')
      fillResult.textContent = res?.error || '未找到文件上传控件'
    }
  } catch {
    fillResult.className = 'result err'
    fillResult.classList.remove('hidden')
    fillResult.textContent = '请先刷新当前招聘页后再试。'
  } finally {
    pdfBtn.disabled = false
  }
})

regBtn.addEventListener('click', async () => {
  const company = companyEl.value.trim()
  const position = positionEl.value.trim()
  if (!company && !position) {
    regMsg.textContent = '请至少填写公司名或岗位名'
    return
  }
  regBtn.disabled = true
  regMsg.textContent = '登记中…'
  try {
    const res = await chrome.runtime.sendMessage({
      type: 'ch:register',
      payload: { company, position, url: currentTab?.url || '', channel: channelEl.value },
    })
    regMsg.textContent = res?.ok
      ? '✓ 已登记到 Career Hub 投递追踪（并已自动关联当前简历版本）'
      : `登记失败：${res?.error || '未知错误'}`
  } finally {
    regBtn.disabled = false
  }
})

init()
