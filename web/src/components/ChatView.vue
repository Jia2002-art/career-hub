<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { api } from '../api'
import type { ChatConfig, ChatMessage, ChatPending, ChatResult, ChatSession } from '../types'
import HubIcon from './HubIcon.vue'

const emit = defineEmits<{ toast: [msg: string, err?: boolean] }>()

const config = ref<ChatConfig | null>(null)
const sessions = ref<ChatSession[]>([])
const currentId = ref('')
const messages = ref<ChatMessage[]>([])
const pending = ref<ChatPending | null>(null)
const input = ref('')
const busy = ref(false)
const streaming = ref(false)
const streamingText = ref('')
const streamPhase = ref('')
const showConfig = ref(false)
const configForm = ref({ provider: 'deepseek', base_url: '', model: '', api_key: '', temperature: 0.2, timeout: 90 })
const chatBody = ref<HTMLElement | null>(null)

const promptExamples = [
  '帮我诊断当前简历，指出最需要改的 3 个问题',
  '按 AI 应用岗风格生成一版简历，并说明改写依据',
  '库里面经里后端岗常问哪些技术栈？给出统计与例子',
  '我的投递漏斗卡在哪个环节？该怎么调整？',
]

const currentSession = computed(() => sessions.value.find(s => s.id === currentId.value) || null)

async function scrollBottom() {
  await nextTick()
  if (chatBody.value) chatBody.value.scrollTop = chatBody.value.scrollHeight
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
  currentId.value = id
  try {
    const data = await api.getChatSession(id)
    messages.value = data.messages
    pending.value = data.messages.filter(m => m.status === 'pending' && m.pending).slice(-1)[0]?.pending || null
    await scrollBottom()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function newSession() {
  try {
    const s = await api.createChatSession()
    sessions.value.unshift(s)
    currentId.value = s.id
    messages.value = []
    pending.value = null
    input.value = ''
    await scrollBottom()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function removeSession(id: string) {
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
    tool_result: null, pending: result.pending, status: result.pending ? 'pending' : (result.error ? 'error' : ''),
    created_at: '',
  })
  pending.value = result.pending
  void loadSessions()
  void scrollBottom()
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
  streaming.value = true
  streamingText.value = ''
  streamPhase.value = '正在思考…'
  messages.value.push({ id: Date.now(), session_id: currentId.value, role: 'user', content: message,
    content_html: '', tool_name: '', tool_args: null, tool_result: null, pending: null, status: '', created_at: '' })
  await scrollBottom()
  const box: { result: ChatResult | null } = { result: null }
  try {
    await api.streamChat(currentId.value, message, (kind, data) => {
      if (kind === 'delta') {
        streamingText.value += String(data.text || '')
        streamPhase.value = ''
      } else if (kind === 'tool_start') {
        streamPhase.value = `正在调用 ${String(data.name || '工具')}…`
      } else if (kind === 'tool_end') {
        appendToolTrace(data)
        streamPhase.value = '正在整理回答…'
      } else if (kind === 'done') {
        box.result = (data.result as ChatResult) || null
      }
      void scrollBottom()
    })
    if (box.result) applyAssistantResult(box.result)
  } catch (e) {
    emit('toast', String(e), true)
    applyAssistantResult({ reply: `请求失败：${e}`, content_html: '', pending: null, error: String(e) })
  } finally {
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
  streamPhase.value = approved ? `正在执行「${tool}」…` : '正在取消…'
  pending.value = null
  if (approved) {
    messages.value.push({ id: Date.now(), session_id: currentId.value, role: 'user',
      content: `已确认执行「${tool}」`, content_html: '', tool_name: '', tool_args: null,
      tool_result: null, pending: null, status: '', created_at: '' })
  }
  await scrollBottom()
  const box: { result: ChatResult | null } = { result: null }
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
    })
    if (box.result) applyAssistantResult(box.result)
  } catch (e) {
    emit('toast', String(e), true)
    applyAssistantResult({ reply: `请求失败：${e}`, content_html: '', pending: null, error: String(e) })
  } finally {
    busy.value = false
    streaming.value = false
    streamingText.value = ''
    streamPhase.value = ''
  }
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
  await Promise.all([loadConfig(), loadSessions(true)])
})
</script>

<template>
  <div class="chat-page">
    <div class="page-head">
      <div>
        <h2>AI 对话助手</h2>
        <p class="muted">基于系统内的面经、简历版本与投递记录回答问题；写操作一律先预览、经你确认后才执行。</p>
      </div>
      <button class="btn ghost" @click="showConfig = !showConfig">
        <HubIcon name="stats" /> 模型配置
      </button>
    </div>

    <div v-if="config && !config.ready" class="banner warn">
      尚未配置模型 API Key，对话不可用。
      <button class="link-btn" @click="showConfig = true">立即配置</button>
    </div>

    <div v-if="showConfig && config" class="card config-card">
      <div class="config-head">
        <h3>模型配置（仅存本机 data/llm_config.json，不进 git）</h3>
        <button class="btn ghost sm" @click="showConfig = false">收起</button>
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
        <span class="muted">
          当前：{{ config.providers[config.provider]?.label || config.provider }} · {{ config.model }}
          <template v-if="config.source === 'env'">（密钥来自环境变量）</template>
        </span>
        <div class="row">
          <button v-if="config.has_api_key" class="btn ghost sm" @click="clearKey">清除密钥</button>
          <button class="btn primary sm" @click="saveConfig">保存配置</button>
        </div>
      </div>
      <p class="muted tiny">
        隐私提示：对话时，相关帖子片段、简历正文或投递记录会发送给你所配置的模型服务；也可用环境变量
        <code>CAREER_HUB_LLM_API_KEY</code> 覆盖本机配置。
      </p>
    </div>

    <div class="chat-layout">
      <aside class="chat-sidebar card">
        <div class="side-head">
          <strong>会话</strong>
          <button class="btn primary sm" @click="newSession"><HubIcon name="plus" /> 新建</button>
        </div>
        <div class="session-list">
          <div v-for="s in sessions" :key="s.id" class="session-item" :class="{ active: s.id === currentId }"
               @click="openSession(s.id)">
            <div class="session-title">{{ s.title }}</div>
            <div class="session-meta">{{ s.last_message || s.updated_at }}</div>
            <button class="session-del" title="删除会话" @click.stop="removeSession(s.id)">
              <HubIcon name="close" />
            </button>
          </div>
          <p v-if="!sessions.length" class="muted tiny pad">暂无会话，点「新建」开始。</p>
        </div>
      </aside>

      <section class="chat-main card">
        <div ref="chatBody" class="chat-body">
          <div v-if="!messages.length" class="empty-chat">
            <h3>问点什么？</h3>
            <p class="muted">回答只依据库内真实数据，并标注规则编号或统计口径；不会编造经历或数字。</p>
            <div class="examples">
              <button v-for="ex in promptExamples" :key="ex" class="example-btn" @click="send(ex)">{{ ex }}</button>
            </div>
          </div>

          <template v-else>
            <div v-for="m in messages" :key="m.id" class="msg" :class="`msg-${m.role}`">
              <div v-if="m.role === 'tool'" class="tool-trace">
                <details>
                  <summary>
                    <span class="tool-tag">{{ m.status === 'error' ? '工具报错' : '工具返回' }}</span>
                    <code>{{ m.tool_name }}</code>
                  </summary>
                  <pre>{{ typeof m.tool_result === 'string' ? m.tool_result : JSON.stringify(m.tool_result, null, 2) }}</pre>
                </details>
              </div>
              <div v-else-if="m.role === 'user'" class="bubble user">{{ m.content }}</div>
              <div v-else class="bubble assistant">
                <div class="markdown" v-html="m.content_html || m.content" />
                <div v-if="m.status === 'pending' && m.pending" class="pending-card">
                  <div class="pending-head">
                    <strong>待确认操作</strong>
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
            </div>
          </template>

          <div v-if="streaming" class="msg msg-assistant">
            <div class="bubble assistant streaming-bubble">
              <div v-if="streamingText" class="stream-text">{{ streamingText }}<span class="stream-cursor" /></div>
              <div v-else class="muted tiny">{{ streamPhase || '正在处理…' }}</div>
            </div>
          </div>
        </div>

        <form class="composer" @submit.prevent="send()">
          <textarea v-model="input" rows="2" :placeholder="busy ? '正在处理…' : '输入问题，Enter 发送，Shift+Enter 换行'"
                    :disabled="busy" @keydown="onKeydown" />
          <button class="btn primary send-btn" type="submit" :disabled="busy || !input.trim()">
            {{ busy ? '处理中…' : '发送' }}
          </button>
        </form>
      </section>
    </div>
  </div>
</template>
