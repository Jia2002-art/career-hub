// Career Hub 浏览器扩展后台服务：代理本机 http://127.0.0.1:8000 接口（避开页面 CSP / 混合内容限制）

const DEFAULT_BASE = 'http://127.0.0.1:8000'

async function getBaseUrl() {
  try {
    const res = await chrome.storage.local.get({ apiBase: DEFAULT_BASE })
    return String(res.apiBase || DEFAULT_BASE).replace(/\/+$/, '')
  } catch {
    return DEFAULT_BASE
  }
}

async function apiFetch(path, options = {}) {
  const base = await getBaseUrl()
  const resp = await fetch(`${base}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  const text = await resp.text()
  let data = null
  try {
    data = JSON.parse(text)
  } catch {
    data = { detail: text }
  }
  if (!resp.ok) {
    throw new Error(data?.detail || `请求失败 (${resp.status})`)
  }
  return data
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || !msg.type) return false

  if (msg.type === 'ch:status') {
    apiFetch('/api/extension/status')
      .then(data => sendResponse({ ok: true, data }))
      .catch(err => sendResponse({ ok: false, error: String(err.message || err) }))
    return true
  }

  if (msg.type === 'ch:plan-fill') {
    apiFetch('/api/extension/plan-fill', {
      method: 'POST',
      body: JSON.stringify(msg.payload || {}),
    })
      .then(data => sendResponse({ ok: true, data }))
      .catch(err => sendResponse({ ok: false, error: String(err.message || err) }))
    return true
  }

  if (msg.type === 'ch:register') {
    apiFetch('/api/extension/register', {
      method: 'POST',
      body: JSON.stringify(msg.payload || {}),
    })
      .then(data => sendResponse({ ok: true, data }))
      .catch(err => sendResponse({ ok: false, error: String(err.message || err) }))
    return true
  }

  return false
})

// 浏览器级快捷键 Alt+Q：直接触发当前激活标签页的智能填表
chrome.commands.onCommand.addListener(async (command) => {
  if (command !== 'trigger-autofill') return
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  if (!tab?.id) return
  chrome.tabs.sendMessage(tab.id, { type: 'ch:run-fill', useLlm: true }).catch(() => {})
})
