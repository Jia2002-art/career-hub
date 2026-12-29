<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import type { ChatCard, ChatConfig, ChatMessage, ChatPending, ChatResult, ChatSession, Post } from '../types'
import HubIcon from './HubIcon.vue'

const emit = defineEmits<{
  toast: [msg: string, err?: boolean]
  openPost: [fingerprint: string]
}>()

const config = ref<ChatConfig | null>(null)
const sessions = ref<ChatSession[]>([])
const sessionQuery = ref('')
const currentId = ref('')
const editingId = ref('')
const editingTitle = ref('')
const messages = ref<ChatMessage[]>([])
const pending = ref<ChatPending | null>(null)
const input = ref('')
const textareaEl = ref<HTMLTextAreaElement | null>(null)
const busy = ref(false)
const streaming = ref(false)
const streamingText = ref('')
const streamPhase = ref('')
const showConfig = ref(false)
const copiedId = ref<number | null>(null)
const postDetail = ref<Post | null>(null)
const postLoading = ref(false)
const pdfPreview = ref<{ title: string; view_url: string; download_url: string } | null>(null)
const favSet = ref<Set<string>>(new Set())
const configForm = ref({ provider: 'deepseek', base_url: '', model: '', api_key: '', temperature: 0.2, timeout: 90 })
const chatBody = ref<HTMLElement | null>(null)
let abortCtrl: AbortController | null = null

const TOOL_LABELS: Record<string, string> = {
  search_posts: '检索面经帖子',
  get_post_detail: '读取帖子正文',
  get_stats: '查看素材库统计',
  list_snippets: '检索简历表达片段',
  diagnose_resume: '规则诊断简历',
  list_resumes: '列出简历与版本',
  get_resume: '读取简历原文',
  compare_versions: '对比简历版本差异',
  list_resume_styles: '查看简历风格档案',
  build_resume: '按风格生成简历',
  export_resume_pdf: '生成简历 PDF',
  nowcoder_collect: '采集牛客公开面经',
  import_files: '导入本地文件',
  get_profile: '读取求职画像',
  update_profile: '更新求职画像',
  list_applications: '查看投递记录',
  application_stats: '分析投递漏斗',
  add_application: '新增投递记录',
  advance_application: '推进投递阶段',
  create_resume: '新建简历',
  save_resume_version: '保存简历新版本',
  rollback_resume: '回滚简历版本',
  list_job_recommendations: '查询推荐职位',
  list_job_sources: '查看职位信息源',
  fetch_job_sources: '拉取职位信息源',
  block_company: '屏蔽/恢复公司',
  get_autofill_profile: '读取求职资料库',
  update_autofill_profile: '更新求职资料库',
}

function toolLabel(name: string): string {
  return TOOL_LABELS[name] || name || '工具'
}

const scenarioCards = [
  {
    tag: '简历诊断',
    title: '诊断当前简历，找出最值得改的 3 处',
    desc: '调用规则引擎 R01–R08 检查量化指标、技术锚点与表达力度',
    prompt: '帮我诊断当前简历，指出最需要改的 3 个问题，并给出素材库里的参考写法',
  },
  {
    tag: '风格改写',
    title: '按目标岗位风格重排并生成新版',
    desc: '支持后端结果前置 / AI 应用项目优先 / 一页纸紧凑 / ATS 保真',
    prompt: '按 AI 应用岗风格生成一版简历，列出逐条改写对照和待补指标清单',
  },
  {
    tag: '面经洞察',
    title: '总结库内高频考点与常问技术栈',
    desc: '基于已收录的真实面经统计分布，并附上对应原帖出处',
    prompt: '库里面经里后端岗常问哪些技术栈？给出统计分布与典型原帖例子',
  },
  {
    tag: '投递复盘',
    title: '分析投递漏斗与各简历版本通过率',
    desc: '定位初筛 / 笔试 / 面试流失瓶颈，给出可执行调整建议',
    prompt: '帮我分析目前的投递漏斗卡在哪个环节、各版本简历初筛通过率如何，该怎么调整？',
  },
]

const quickChips = [
  { label: '诊断我的简历', prompt: '帮我诊断当前简历，指出最需要改的 3 个问题' },
  { label: '直接润色简历', prompt: '请读取我当前的简历，帮我逐条润色项目/实习描述（不编造指标），给出改前改后对照，确认后存为新版本' },
  { label: '投递漏斗复盘', prompt: '分析我的投递漏斗和各版本通过率，告诉我下一步重点改什么' },
  { label: '查看我的画像', prompt: '查看我当前的求职画像，看看库里最匹配的前 5 篇帖子是什么' },
  { label: '查高频面经', prompt: '搜一下库里最近的高频面经，总结常问的技术点' },
]

const filteredSessions = computed(() => {
  const kw = sessionQuery.value.trim().toLowerCase()
  if (!kw) return sessions.value
  return sessions.value.filter(s =>
    (s.title || '').toLowerCase().includes(kw) || (s.last_message || '').toLowerCase().includes(kw),
  )
})

const currentSession = computed(() => sessions.value.find(s => s.id === currentId.value) || null)

const lastAssistantId = computed(() => {
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const m = messages.value[i]
    if (m.role === 'assistant' && m.status !== 'pending') return m.id
  }
  return null
})

const lastUserPrompt = computed(() => {
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const m = messages.value[i]
    if (m.role === 'user' && !m.content.startsWith('已确认执行「')) return m.content
  }
  return ''
})

const modelBadge = computed(() => {
  if (!config.value) return '加载中…'
  const label = config.value.providers[config.value.provider]?.label || config.value.provider
  return `${label} · ${config.value.model || '未选模型'}`
})

function fmtShortTime(iso: string): string {
  if (!iso) return ''
  const s = iso.replace('T', ' ')
  const today = new Date().toISOString().slice(0, 10)
  if (s.startsWith(today)) return s.slice(11, 16)
  return s.slice(5, 16)
}

function formatToolResult(raw: unknown): string {
  if (typeof raw === 'string') {
    const t = raw.trim()
    if ((t.startsWith('{') && t.endsWith('}')) || (t.startsWith('[') && t.endsWith(']'))) {
      try {
        return JSON.stringify(JSON.parse(t), null, 2)
      } catch {
        return raw
      }
    }
    return raw
  }
  return JSON.stringify(raw, null, 2)
}

function autoResize() {
  const el = textareaEl.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(180, Math.max(44, el.scrollHeight))}px`
}

watch(input, () => { void nextTick(autoResize) })

async function scrollBottom(force = false) {
  await nextTick()
  const el = chatBody.value
  if (!el) return
  if (force) {
    el.scrollTop = el.scrollHeight
    return
  }
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 140
  if (nearBottom) el.scrollTop = el.scrollHeight
}

async function loadConfig() {
  try {
    config.value = await api.chatConfig()
    configForm.value = {
      provider: config.value.provider,
      base_url: config.value.base_url,
      model: config.value.model,
      api_key: '',
      temperature: config.value.temperature,
      timeout: config.value.timeout,
    }
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function loadSessions(selectFirst = false) {
  try {
    sessions.value = (await api.chatSessions()).items
    if (selectFirst && !currentId.value && sessions.value.length) {
      await openSession(sessions.value[0].id)
    }
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function openSession(id: string) {
  if (busy.value) return
  currentId.value = id
  editingId.value = ''
  try {
    const data = await api.getChatSession(id)
    messages.value = data.messages
    pending.value = data.messages.filter(m => m.status === 'pending' && m.pending).slice(-1)[0]?.pending || null
    await scrollBottom(true)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function newSession() {
  if (busy.value) return
  try {
    const s = await api.createChatSession()
    sessions.value.unshift(s)
    currentId.value = s.id
    messages.value = []
    pending.value = null
    input.value = ''
    await scrollBottom(true)
    await nextTick()
    textareaEl.value?.focus()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function startRename(s: ChatSession) {
  editingId.value = s.id
  editingTitle.value = s.title
}

async function commitRename(s: ChatSession) {
  const title = editingTitle.value.trim()
  editingId.value = ''
  if (!title || title === s.title) return
  try {
    const updated = await api.renameChatSession(s.id, title)
    const idx = sessions.value.findIndex(x => x.id === s.id)
    if (idx >= 0) sessions.value[idx] = { ...sessions.value[idx], ...updated }
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function removeSession(id: string) {
  if (busy.value && currentId.value === id) return
  try {
    await api.deleteChatSession(id)
    sessions.value = sessions.value.filter(s => s.id !== id)
    if (currentId.value === id) {
      currentId.value = ''
      messages.value = []
      pending.value = null
      if (sessions.value.length) await openSession(sessions.value[0].id)
    }
    emit('toast', '已删除对话')
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function appendToolTrace(data: Record<string, any>) {
  messages.value.push({
    id: Date.now() + Math.random(), session_id: currentId.value, role: 'tool',
    content: '', content_html: '', tool_name: String(data.name || ''),
    tool_args: null, tool_result: String(data.summary || ''), pending: null,
    status: data.is_error ? 'error' : (data.confirmed ? 'confirmed' : 'ok'), created_at: '',
  })
}

function applyAssistantResult(result: ChatResult) {
  messages.value.push({
    id: Date.now() + Math.random(), session_id: currentId.value, role: 'assistant',
    content: result.reply, content_html: result.content_html, tool_name: '', tool_args: null,
    tool_result: null, pending: result.pending, cards: result.cards || [],
    status: result.pending ? 'pending' : (result.error ? 'error' : ''),
    created_at: new Date().toISOString().slice(0, 19),
  })
  pending.value = result.pending
  void loadSessions()
  void scrollBottom(true)
}

async function openCard(card: ChatCard) {
  if (card.kind === 'post' && card.fingerprint) {
    postLoading.value = true
    try {
      postDetail.value = await api.postDetail(card.fingerprint)
    } catch (e) {
      emit('toast', String(e), true)
    } finally {
      postLoading.value = false
    }
  } else if (card.kind === 'pdf' && card.view_url) {
    pdfPreview.value = {
      title: card.title,
      view_url: card.view_url,
      download_url: card.download_url || `${card.view_url}?download=1`,
    }
  }
}

async function loadFavorites() {
  try {
    const r = await api.favorites()
    favSet.value = new Set(r.fingerprints || [])
  } catch {
    // ignore
  }
}

async function toggleFav(fp: string) {
  const on = favSet.value.has(fp)
  try {
    if (on) {
      await api.removeFavorite(fp)
      const next = new Set(favSet.value)
      next.delete(fp)
      favSet.value = next
    } else {
      await api.addFavorite(fp)
      const next = new Set(favSet.value)
      next.add(fp)
      favSet.value = next
    }
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function onGlobalKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (postDetail.value) postDetail.value = null
    else if (pdfPreview.value) pdfPreview.value = null
  }
}

function fmtCardSize(n?: number): string {
  if (!n) return ''
  return n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`
}

function stopStream() {
  if (!abortCtrl) return
  abortCtrl.abort()
  abortCtrl = null
}

async function send(text = '') {
  const message = (text || input.value).trim()
  if (!message || busy.value) return
  if (!currentId.value) await newSession()
  if (!config.value?.ready) {
    showConfig.value = true
    emit('toast', '请先配置模型 API Key', true)
    return
  }
  busy.value = true
  input.value = ''
  void nextTick(autoResize)
  streaming.value = true
  streamingText.value = ''
  streamPhase.value = '正在思考…'
  messages.value.push({
    id: Date.now(), session_id: currentId.value, role: 'user', content: message,
    content_html: '', tool_name: '', tool_args: null, tool_result: null, pending: null,
    status: '', created_at: new Date().toISOString().slice(0, 19),
  })
  await scrollBottom(true)
  const box: { result: ChatResult | null } = { result: null }
  abortCtrl = new AbortController()
  try {
    await api.streamChat(currentId.value, message, (kind, data) => {
      if (kind === 'delta') {
        streamingText.value += String(data.text || '')
        streamPhase.value = ''
      } else if (kind === 'tool_start') {
        streamPhase.value = `正在调用「${toolLabel(String(data.name || ''))}」…`
      } else if (kind === 'tool_end') {
        appendToolTrace(data)
        streamPhase.value = '正在整理回答…'
      } else if (kind === 'done') {
        box.result = (data.result as ChatResult) || null
      }
      void scrollBottom()
    }, abortCtrl.signal)
    if (box.result) applyAssistantResult(box.result)
  } catch (e: any) {
    if (e?.name === 'AbortError') {
      const partial = streamingText.value.trim()
      applyAssistantResult({
        reply: partial ? `${partial}\n\n（已手动停止生成）` : '已停止本次生成。',
        content_html: '',
        pending: null,
      })
    } else {
      emit('toast', String(e), true)
      applyAssistantResult({ reply: `请求失败：${e}`, content_html: '', pending: null, error: String(e) })
    }
  } finally {
    abortCtrl = null
    busy.value = false
    streaming.value = false
    streamingText.value = ''
    streamPhase.value = ''
  }
}

async function confirm(approved: boolean) {
  if (!currentId.value || busy.value) return
  busy.value = true
  streaming.value = true
  streamingText.value = ''
  const tool = pending.value?.tool || ''
  streamPhase.value = approved ? `正在执行「${toolLabel(tool)}」…` : '正在取消…'
  pending.value = null
  if (approved) {
    messages.value.push({
      id: Date.now(), session_id: currentId.value, role: 'user',
      content: `已确认执行「${toolLabel(tool)}」`, content_html: '', tool_name: '', tool_args: null,
      tool_result: null, pending: null, status: '', created_at: new Date().toISOString().slice(0, 19),
    })
  }
  await scrollBottom(true)
  const box: { result: ChatResult | null } = { result: null }
  abortCtrl = new AbortController()
  try {
    await api.streamConfirm(currentId.value, approved, (kind, data) => {
      if (kind === 'tool_end') appendToolTrace(data)
      else if (kind === 'delta') {
        streamingText.value += String(data.text || '')
        streamPhase.value = ''
      } else if (kind === 'done') {
        box.result = (data.result as ChatResult) || null
      }
      void scrollBottom()
    }, abortCtrl.signal)
    if (box.result) applyAssistantResult(box.result)
  } catch (e: any) {
    if (e?.name === 'AbortError') {
      applyAssistantResult({ reply: streamingText.value.trim() || '已停止本次输出。', content_html: '', pending: null })
    } else {
      emit('toast', String(e), true)
      applyAssistantResult({ reply: `请求失败：${e}`, content_html: '', pending: null, error: String(e) })
    }
  } finally {
    abortCtrl = null
    busy.value = false
    streaming.value = false
    streamingText.value = ''
    streamPhase.value = ''
  }
}

async function copyMessage(m: ChatMessage) {
  const text = m.content || ''
  if (!text) return
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else throw new Error('no clipboard')
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    ta.remove()
  }
  copiedId.value = m.id
  emit('toast', '已复制回复内容')
  window.setTimeout(() => { if (copiedId.value === m.id) copiedId.value = null }, 1800)
}

function regenerateLast() {
  if (busy.value || !lastUserPrompt.value) return
  void send(lastUserPrompt.value)
}

function onProviderChange() {
  const preset = config.value?.providers[configForm.value.provider]
  if (preset && preset.base_url) {
    configForm.value.base_url = preset.base_url
    configForm.value.model = preset.model
  }
}

async function saveConfig() {
  try {
    const payload: Record<string, unknown> = { ...configForm.value }
    if (!payload.api_key) delete payload.api_key
    config.value = await api.saveChatConfig(payload)
    configForm.value.api_key = ''
    showConfig.value = false
    emit('toast', config.value.ready ? '模型配置已保存到本机' : '配置已保存，仍需填写 API Key')
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function clearKey() {
  try {
    config.value = await api.saveChatConfig({ clear_api_key: true })
    emit('toast', '已清除本机 API Key')
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function previewEntries(obj: Record<string, unknown> | null): Array<[string, string]> {
  if (!obj) return []
  return Object.entries(obj).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)])
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    void send()
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKeydown)
  await Promise.all([loadConfig(), loadSessions(true), loadFavorites()])
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  stopStream()
})
</script>

<template>
  <div class="chat-page">
    <div class="chat-topbar">
      <div class="chat-topbar-left">
        <h2>AI 对话助手</h2>
        <span class="chat-cap-pill">28 项本地工具 · 覆盖面经/简历/职位/资料/投递 · 写操作需确认</span>
      </div>
    </div>

    <div v-if="config && !config.ready && !showConfig" class="banner warn chat-warn">
      尚未配置模型 API Key，对话不可用。
      <button class="link-btn" @click="showConfig = true">在下方输入框配置</button>
    </div>

    <div class="chat-layout">
      <aside class="chat-sidebar card">
        <div class="side-head">
          <strong>历史会话</strong>
          <button class="btn primary sm" :disabled="busy" @click="newSession"><HubIcon name="plus" /> 新建</button>
        </div>
        <div class="session-search">
          <HubIcon name="search" />
          <input v-model="sessionQuery" type="search" placeholder="搜索会话…" />
        </div>
        <div class="session-list">
          <div v-for="s in filteredSessions" :key="s.id" class="session-item" :class="{ active: s.id === currentId }"
               @click="openSession(s.id)">
            <template v-if="editingId === s.id">
              <input v-model="editingTitle" class="session-rename-input" autofocus
                     @click.stop @keydown.enter.prevent="commitRename(s)"
                     @keydown.esc="editingId = ''" @blur="commitRename(s)" />
            </template>
            <template v-else>
              <div class="session-title" @dblclick.stop="startRename(s)">{{ s.title }}</div>
              <div class="session-meta">
                <span>{{ s.last_message || '空会话' }}</span>
                <span class="session-time">{{ fmtShortTime(s.updated_at) }}</span>
              </div>
              <div class="session-actions">
                <button class="session-act" title="重命名" @click.stop="startRename(s)">✎</button>
                <button class="session-act danger" title="删除会话" @click.stop="removeSession(s.id)">
                  <HubIcon name="close" />
                </button>
              </div>
            </template>
          </div>
          <p v-if="!filteredSessions.length" class="muted tiny pad">
            {{ sessionQuery ? '没有匹配的会话' : '暂无会话，点「新建」开始。' }}
          </p>
        </div>
      </aside>

      <section class="chat-main card">
        <div v-if="currentSession" class="chat-main-head">
          <strong class="chat-main-title">{{ currentSession.title }}</strong>
          <span class="muted tiny">{{ messages.filter(m => m.role !== 'tool').length }} 条对话</span>
        </div>

        <div ref="chatBody" class="chat-body">
          <div v-if="!messages.length && !streaming" class="empty-chat">
            <div class="empty-badge">Career Hub AI</div>
            <h3>今天想先推进哪件事？</h3>
            <p class="muted">所有回答均基于你本机库里的面经、简历版本与投递记录；任何写操作都会先给你看摘要、确认后才执行。</p>
            <div class="scenario-grid">
              <button v-for="c in scenarioCards" :key="c.title" class="scenario-card" @click="send(c.prompt)">
                <span class="scenario-tag">{{ c.tag }}</span>
                <strong>{{ c.title }}</strong>
                <span class="scenario-desc">{{ c.desc }}</span>
              </button>
            </div>
          </div>

          <template v-else>
            <div v-for="m in messages" :key="m.id" class="msg" :class="`msg-${m.role}`">
              <div v-if="m.role === 'tool'" class="tool-trace">
                <details>
                  <summary>
                    <span class="tool-dot" :class="m.status === 'error' ? 'err' : (m.status === 'confirmed' ? 'info' : 'ok')" />
                    <span class="tool-name-zh">{{ toolLabel(m.tool_name) }}</span>
                    <code class="tool-code">{{ m.tool_name }}</code>
                    <span class="tool-state">{{ m.status === 'error' ? '失败' : (m.status === 'confirmed' ? '已确认执行' : '已完成') }}</span>
                  </summary>
                  <pre>{{ formatToolResult(m.tool_result) }}</pre>
                </details>
              </div>

              <div v-else-if="m.role === 'user'" class="msg-row user-row">
                <div class="bubble user">{{ m.content }}</div>
                <span class="avatar avatar-user" aria-hidden="true">我</span>
              </div>

              <div v-else class="msg-row assistant-row">
                <span class="avatar avatar-ai" aria-hidden="true">AI</span>
                <div class="bubble-wrap">
                  <div class="bubble assistant">
                    <div class="markdown" v-html="m.content_html || m.content" />
                    <div v-if="m.status === 'pending' && m.pending" class="pending-card">
                      <div class="pending-head">
                        <strong>待确认操作</strong>
                        <span class="pending-tool-zh">{{ toolLabel(m.pending.tool) }}</span>
                        <code>{{ m.pending.tool }}</code>
                      </div>
                      <p v-if="m.pending.hint" class="muted tiny">{{ m.pending.hint }}</p>
                      <table class="pending-table">
                        <tbody>
                          <tr v-for="[k, v] in previewEntries(m.pending.preview)" :key="k">
                            <th>{{ k }}</th>
                            <td>{{ v }}</td>
                          </tr>
                        </tbody>
                      </table>
                      <div class="row pending-actions">
                        <button class="btn primary sm" :disabled="busy" @click="confirm(true)">确认执行</button>
                        <button class="btn ghost sm" :disabled="busy" @click="confirm(false)">取消</button>
                      </div>
                    </div>
                  </div>
                  <div v-if="m.cards && m.cards.length" class="chat-cards">
                    <div v-for="(c, ci) in m.cards" :key="c.fingerprint || c.view_url || ci"
                         class="chat-card" :class="`chat-card-${c.kind}`" @click="openCard(c)">
                      <template v-if="c.kind === 'post'">
                        <div class="chat-card-head">
                          <span v-if="c.content_type" class="chat-card-type">{{ c.content_type }}</span>
                          <span v-for="co in (c.companies || []).slice(0, 2)" :key="co" class="chat-card-co">{{ co }}</span>
                          <span v-if="c.percent" class="chat-card-match">✦ {{ c.percent }}%</span>
                        </div>
                        <div class="chat-card-title">{{ c.title }}</div>
                        <div v-if="c.tech_stack && c.tech_stack.length" class="chat-card-tags">
                          <span v-for="t in c.tech_stack.slice(0, 4)" :key="t">{{ t }}</span>
                        </div>
                        <div class="chat-card-foot">
                          <span class="chat-card-go">{{ postLoading ? '加载中…' : '查看全文' }}</span>
                          <a v-if="c.url" class="chat-card-ext" :href="c.url" target="_blank" rel="noopener"
                             @click.stop>原文 ↗</a>
                        </div>
                      </template>
                      <template v-else-if="c.kind === 'pdf'">
                        <div class="chat-card-head">
                          <span class="chat-card-type">PDF 简历</span>
                          <span v-if="c.pages" class="chat-card-co">{{ c.pages }} 页</span>
                          <span v-if="c.size" class="chat-card-co">{{ fmtCardSize(c.size) }}</span>
                        </div>
                        <div class="chat-card-title">{{ c.title }}</div>
                        <div class="chat-card-foot">
                          <span class="chat-card-go">预览 PDF →</span>
                          <a v-if="c.download_url" class="chat-card-ext" :href="c.download_url" download
                             @click.stop>下载 ↓</a>
                        </div>
                      </template>
                    </div>
                  </div>
                  <div v-if="m.status !== 'pending' && m.content" class="msg-actions">
                    <button class="msg-act-btn" @click="copyMessage(m)">
                      {{ copiedId === m.id ? '✓ 已复制' : '复制' }}
                    </button>
                    <button v-if="m.id === lastAssistantId && lastUserPrompt && !busy" class="msg-act-btn"
                            @click="regenerateLast">
                      重新生成
                    </button>
                    <span v-if="m.created_at" class="msg-time">{{ fmtShortTime(m.created_at) }}</span>
                  </div>
                </div>
              </div>
            </div>
          </template>

          <div v-if="streaming" class="msg msg-assistant">
            <div class="msg-row assistant-row">
              <span class="avatar avatar-ai pulse" aria-hidden="true">AI</span>
              <div class="bubble assistant streaming-bubble">
                <div v-if="streamPhase" class="stream-phase">
                  <span class="phase-dot" />
                  <span>{{ streamPhase }}</span>
                </div>
                <div v-if="streamingText" class="stream-text">{{ streamingText }}<span class="stream-cursor" /></div>
              </div>
            </div>
          </div>
        </div>

        <div class="composer-wrap">
          <div v-if="showConfig && config" class="composer-config">
            <div class="config-head">
              <h3>模型配置（仅存本机 data/llm_config.json）</h3>
              <button class="btn ghost sm" type="button" @click="showConfig = false">收起</button>
            </div>
            <div class="form-grid">
              <label>
                <span>服务商预设</span>
                <select v-model="configForm.provider" @change="onProviderChange">
                  <option v-for="(info, key) in config.providers" :key="key" :value="key">{{ info.label }}</option>
                </select>
              </label>
              <label>
                <span>API Key</span>
                <input v-model="configForm.api_key" type="password" autocomplete="off"
                       :placeholder="config.has_api_key ? `已配置 ${config.api_key_mask}（留空保持不变）` : '粘贴 API Key'" />
              </label>
              <label class="wide">
                <span>Base URL（OpenAI 兼容）</span>
                <input v-model="configForm.base_url" type="text" placeholder="https://api.deepseek.com/v1" />
              </label>
              <label>
                <span>模型名</span>
                <input v-model="configForm.model" type="text" placeholder="deepseek-chat" />
              </label>
              <label>
                <span>温度</span>
                <input v-model.number="configForm.temperature" type="number" min="0" max="1" step="0.1" />
              </label>
              <label>
                <span>超时（秒）</span>
                <input v-model.number="configForm.timeout" type="number" min="10" max="300" step="10" />
              </label>
            </div>
            <div class="config-foot">
              <span class="muted tiny">
                当前：{{ modelBadge }}
                <template v-if="config.source === 'env'">（密钥来自环境变量）</template>
              </span>
              <div class="row">
                <button v-if="config.has_api_key" class="btn ghost sm" type="button" @click="clearKey">清除密钥</button>
                <button class="btn primary sm" type="button" @click="saveConfig">保存配置</button>
              </div>
            </div>
          </div>

          <div class="quick-chips">
            <button v-for="chip in quickChips" :key="chip.label" class="quick-chip" :disabled="busy"
                    @click="send(chip.prompt)">
              {{ chip.label }}
            </button>
          </div>
          <form class="composer-box" @submit.prevent="send()">
            <textarea ref="textareaEl" v-model="input" rows="1"
                      :placeholder="busy ? '助手正在回答，可随时点击停止…' : '输入问题，Enter 发送，Shift+Enter 换行'"
                      :disabled="busy" @keydown="onKeydown" />
            <div class="composer-bar">
              <button class="model-pill" :class="{ active: showConfig, ready: config?.ready }" type="button"
                      @click="showConfig = !showConfig">
                <span class="status-dot" :class="config?.ready ? 'ok' : 'warn'" />
                <span>{{ modelBadge }}</span>
                <span class="model-pill-action">{{ showConfig ? '收起 ▲' : '切换/配置 ▾' }}</span>
              </button>
              <div class="row">
                <span class="muted tiny composer-hint">Enter 发送 · Shift+Enter 换行</span>
                <button v-if="streaming" class="btn stop-btn sm" type="button" @click="stopStream">停止</button>
                <button v-else class="btn primary send-btn sm" type="submit" :disabled="busy || !input.trim()">发送</button>
              </div>
            </div>
          </form>
        </div>
      </section>
    </div>

    <div v-if="postDetail" class="modal-mask" @click.self="postDetail = null">
      <div class="modal">
        <div class="modal-head">
          <div style="flex:1">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap">
              <strong style="font-size:13px">{{ postDetail.author || '匿名' }}</strong>
              <span class="muted">{{ postDetail.publish_time || '' }}</span>
              <button class="fav-btn" :class="{ on: favSet.has(postDetail.fingerprint) }"
                      @click.stop="toggleFav(postDetail.fingerprint)">
                <HubIcon name="bookmark" /> {{ favSet.has(postDetail.fingerprint) ? '已收藏' : '收藏' }}
              </button>
            </div>
            <h3>{{ postDetail.title }}</h3>
            <div style="margin-top:8px">
              <span v-if="postDetail.content_type" class="chip">{{ postDetail.content_type }}</span>
              <span v-for="t in postDetail.job_tracks" :key="'t'+t" class="chip green">{{ t }}</span>
              <span v-for="t in postDetail.tech_stack" :key="'s'+t" class="chip">{{ t }}</span>
              <span v-for="c in postDetail.companies" :key="'c'+c" class="chip amber">{{ c }}</span>
            </div>
          </div>
          <button class="btn sm" @click="postDetail = null">关闭</button>
        </div>
        <div v-if="postDetail.ocr?.length" class="detail-ocr">
          <div class="detail-ocr-title">图片文字摘录（OCR）</div>
          <div v-for="o in postDetail.ocr" :key="o.image_url" class="detail-ocr-item">
            <pre>{{ o.text }}</pre>
          </div>
        </div>
        <div v-if="postDetail.content_html" class="article md" v-html="postDetail.content_html"></div>
        <div v-else class="article plain">{{ postDetail.content }}</div>
        <div class="row" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border);justify-content:space-between">
          <a v-if="postDetail.url" :href="postDetail.url" target="_blank" rel="noopener" class="btn sm">查看原文 ↗</a>
          <button class="btn ghost sm" @click="emit('openPost', postDetail.fingerprint); postDetail = null">在帖子库中打开 →</button>
        </div>
      </div>
    </div>

    <div v-if="pdfPreview" class="modal-mask pdf-mask" @click.self="pdfPreview = null">
      <div class="pdf-modal">
        <div class="pdf-modal-head">
          <div class="pdf-modal-title"><strong>{{ pdfPreview.title }}</strong></div>
          <div class="row" style="gap:8px">
            <a class="btn sm" :href="pdfPreview.view_url" target="_blank" rel="noopener">新标签打开</a>
            <a class="btn sm" :href="pdfPreview.download_url" download>下载</a>
            <button class="btn sm" @click="pdfPreview = null">关闭（Esc）</button>
          </div>
        </div>
        <iframe class="pdf-frame" :src="pdfPreview.view_url" :title="pdfPreview.title"></iframe>
      </div>
    </div>
  </div>
</template>
