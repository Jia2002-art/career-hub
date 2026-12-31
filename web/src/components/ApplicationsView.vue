<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import HubIcon from './HubIcon.vue'
import type {
  ApplicationOptions, ApplicationRecord, ApplicationStats, FunnelRow, VersionStat,
} from '../types'

const emit = defineEmits<{ (e: 'toast', msg: string, err?: boolean): void }>()

const allItems = ref<ApplicationRecord[]>([])
const drafts = ref<ApplicationRecord[]>([])
const stats = ref<ApplicationStats | null>(null)
const options = ref<ApplicationOptions>({ resumes: [], companies: [], channels: [], stages: [], outcomes: [] })
const APPS_FILTER_KEY = 'career_hub_apps_filters_v1'
function loadSavedAppFilters(): Record<string, any> {
  try {
    return JSON.parse(localStorage.getItem(APPS_FILTER_KEY) || '{}') || {}
  } catch {
    return {}
  }
}
const _savedApp = loadSavedAppFilters()
const statusFilter = ref<'all' | 'active' | 'offer' | 'rejected' | 'withdrawn'>(
  ['all', 'active', 'offer', 'rejected', 'withdrawn'].includes(_savedApp.statusFilter) ? _savedApp.statusFilter : 'all',
)
const q = ref<string>(typeof _savedApp.q === 'string' ? _savedApp.q : '')
watch([statusFilter, q], () => {
  try {
    localStorage.setItem(APPS_FILTER_KEY, JSON.stringify({ statusFilter: statusFilter.value, q: q.value }))
  } catch { /* ignore */ }
})
const saving = ref(false)
const capturing = ref(false)
const countdown = ref(0)
const fileInput = ref<HTMLInputElement | null>(null)
const showNoticeBox = ref(false)
const noticeText = ref('')
const parsingNotice = ref(false)
const postsOpenId = ref<string | null>(null)
const relatedPostsMap = ref<Record<string, { loading: boolean; total: number; items: Array<{ post_id: string; title: string; company: string; content_type: string; tech_stack: string[]; url: string; created_at: string; excerpt: string }> }>>({})

async function submitNoticeText() {
  const txt = noticeText.value.trim()
  if (!txt || parsingNotice.value) return
  parsingNotice.value = true
  try {
    const res = await api.captureApplication(txt)
    noticeText.value = ''
    showNoticeBox.value = false
    emit('toast', res.draft.kind === 'update'
      ? `已识别为状态更新：${res.draft.company || ''} · ${res.draft.signal_label || '进度变化'}，请在上方草稿确认`
      : `已解析出草稿：${res.draft.company || '待补充公司'}，请在上方核对确认`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    parsingNotice.value = false
  }
}

async function toggleRelatedPosts(a: ApplicationRecord) {
  if (postsOpenId.value === a.id) {
    postsOpenId.value = null
    return
  }
  postsOpenId.value = a.id
  if (!relatedPostsMap.value[a.id]) {
    relatedPostsMap.value[a.id] = { loading: true, total: 0, items: [] }
    try {
      const res = await api.applicationRelatedPosts(a.id)
      relatedPostsMap.value[a.id] = { loading: false, total: res.total, items: res.items }
    } catch (e) {
      relatedPostsMap.value[a.id] = { loading: false, total: 0, items: [] }
      emit('toast', String(e), true)
    }
  }
}

const showForm = ref(false)
const editingId = ref<string | null>(null)
const editingDraft = ref(false)
const jumpStage = ref('')
const jumpDate = ref(todayStr())

const form = reactive({
  company: '', position: '', channel: '', applied_at: todayStr(),
  resume_id: '', resume_version: null as number | null,
  outcome: '', note: '', url: '',
})

let pollTimer: number | undefined
let cdTimer: number | undefined

function todayStr(): string {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

const filters: Array<{ key: typeof statusFilter.value; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'active', label: '进行中' },
  { key: 'offer', label: 'Offer' },
  { key: 'rejected', label: '未通过' },
  { key: 'withdrawn', label: '已放弃' },
]

const items = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return allItems.value.filter(a => {
    if (statusFilter.value === 'active' && a.outcome !== '') return false
    if (statusFilter.value !== 'all' && statusFilter.value !== 'active' && a.outcome !== statusFilter.value) return false
    if (kw) {
      const hay = `${a.company} ${a.position} ${a.channel} ${a.note}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const formResume = computed(() => options.value.resumes.find(r => r.id === form.resume_id) || null)
const formVersions = computed(() => formResume.value?.versions ?? [])
const editingRecord = computed(() =>
  allItems.value.find(x => x.id === editingId.value) || drafts.value.find(x => x.id === editingId.value) || null,
)

const stageOrder = computed(() => options.value.stages.map(s => s.key))
const jumpStages = computed(() => {
  const rec = editingRecord.value
  if (!rec) return []
  const idx = stageOrder.value.indexOf(rec.highest_stage)
  return options.value.stages.slice(idx + 1)
})

function countFor(key: typeof statusFilter.value): number {
  if (key === 'all') return allItems.value.length
  if (key === 'active') return allItems.value.filter(a => a.outcome === '').length
  return allItems.value.filter(a => a.outcome === key).length
}

function pct(x: number): string {
  return `${Math.round((x || 0) * 100)}%`
}
function ratio(n: number, d: number): number {
  return d ? n / d : 0
}
function barWidth(f: FunnelRow): string {
  const total = stats.value?.totals.applications || 0
  if (!total || !f.reached) return '0%'
  return `${Math.max(6, Math.round((f.reached / total) * 100))}%`
}
function rateClass(g: VersionStat): string {
  if (g.applications < 2) return ''
  if (g.screening_rate >= 0.5) return 'app-rate-good'
  if (g.screening_rate === 0) return 'app-rate-bad'
  return ''
}
function statusClass(a: ApplicationRecord): string {
  if (a.outcome === 'offer') return 'green'
  if (a.outcome === 'rejected') return 'red'
  if (a.outcome === 'withdrawn') return ''
  return 'blue'
}
function stageLabel(key: string): string {
  return options.value.stages.find(s => s.key === key)?.label || key
}
function versionsOf(rid: string) {
  return options.value.resumes.find(r => r.id === rid)?.versions ?? []
}

// ---------- 每条记录的时间线 ----------
type TlResult = 'passed' | 'failed' | 'invited' | 'neutral'
interface TimelineNode {
  date: string
  label: string
  result: TlResult
  tag: string
  note: string
}
const SOURCE_LABELS: Record<string, string> = { manual: '手动记录', screen_ocr: '截屏识别', csv_import: 'CSV 导入' }
function sourceLabel(s: string): string {
  return SOURCE_LABELS[s] || s || '手动记录'
}
function fmtTime(t: string): string {
  return (t || '').replace('T', ' ').slice(0, 16) || '—'
}
const expandedIds = ref<Set<string>>(new Set())
function toggleTimeline(id: string) {
  const next = new Set(expandedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedIds.value = next
}

/** 事件表 → 时间线节点；缺 applied 事件或结果状态没有对应事件时补一个兜底节点。 */
function timelineOf(a: ApplicationRecord): TimelineNode[] {
  const nodes: TimelineNode[] = []
  const evs = a.events || []
  if (!evs.some(e => e.stage === 'applied' && e.result === 'passed')) {
    nodes.push({ date: a.applied_at, label: stageLabel('applied'), result: 'passed', tag: '已投递', note: '' })
  }
  for (const e of evs) {
    const failed = e.result === 'failed'
    const invited = e.result === 'invited'
    nodes.push({
      date: e.happened_at || '',
      label: invited ? (e.note || `${stageLabel(e.stage)}邀约`) : stageLabel(e.stage),
      result: failed ? 'failed' : invited ? 'invited' : 'passed',
      tag: failed ? '未通过' : invited ? '待参加' : e.stage === 'applied' ? '已投递' : '已通过',
      note: invited ? '' : (e.note || ''),
    })
  }
  const lastDate = a.last_activity || a.applied_at || ''
  const hasFailed = evs.some(e => e.result === 'failed')
  const hasOffer = evs.some(e => e.stage === 'offer' && e.result === 'passed')
  if (a.outcome === 'offer' && !hasOffer) {
    nodes.push({ date: lastDate, label: stageLabel('offer'), result: 'passed', tag: '已拿 Offer', note: '' })
  } else if (a.outcome === 'rejected' && !hasFailed) {
    nodes.push({ date: lastDate, label: '未通过', result: 'failed', tag: '未通过', note: '' })
  } else if (a.outcome === 'withdrawn') {
    nodes.push({ date: lastDate, label: '主动放弃流程', result: 'neutral', tag: '已结束', note: '' })
  }
  return nodes
}
const timelines = computed(() => {
  const m: Record<string, TimelineNode[]> = {}
  for (const a of allItems.value) m[a.id] = timelineOf(a)
  return m
})
function duplicateOf(d: ApplicationRecord): ApplicationRecord | null {
  const co = (d.company || '').trim()
  if (!co) return null
  const pos = (d.position || '').trim().toLowerCase()
  return allItems.value.find(a => {
    if (a.outcome === 'rejected' || a.outcome === 'withdrawn') return false
    if (a.company.trim() !== co) return false
    const other = (a.position || '').trim().toLowerCase()
    return !pos || !other || pos.includes(other) || other.includes(pos)
  }) || null
}

function syncDraftDefaults() {
  if (options.value.resumes.length !== 1) return
  const only = options.value.resumes[0]
  for (const d of drafts.value) {
    if (!d.resume_id) {
      d.resume_id = only.id
      d.resume_version = only.current_version
    }
  }
}

async function loadOptions() {
  try {
    options.value = await api.applicationOptions()
    syncDraftDefaults()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function loadAll() {
  try {
    const [list, st] = await Promise.all([api.applications({}), api.applicationStats()])
    allItems.value = list.items
    drafts.value = list.drafts
    stats.value = st
    syncDraftDefaults()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function pollDrafts() {
  if (showForm.value) return
  try {
    const res = await api.applicationDrafts()
    const known = new Set(drafts.value.map(d => d.id))
    const fresh = res.items.filter(d => !known.has(d.id))
    if (fresh.length) {
      emit('toast', `收到 ${fresh.length} 条新的截屏识别草稿，请核对确认`)
      await loadAll()
    }
  } catch {
    // 轮询失败静默处理，避免打断操作
  }
}

// ---------- 表单 ----------
function openCreate() {
  editingId.value = null
  editingDraft.value = false
  const only = options.value.resumes.length === 1 ? options.value.resumes[0] : null
  Object.assign(form, {
    company: '', position: '', channel: '', applied_at: todayStr(),
    resume_id: only ? only.id : '',
    resume_version: only ? only.current_version : null,
    outcome: '', note: '', url: '',
  })
  jumpStage.value = ''
  jumpDate.value = todayStr()
  showForm.value = true
}

function openEdit(rec: ApplicationRecord) {
  editingId.value = rec.id
  editingDraft.value = false
  Object.assign(form, {
    company: rec.company, position: rec.position, channel: rec.channel,
    applied_at: rec.applied_at || todayStr(),
    resume_id: rec.resume_id || '', resume_version: rec.resume_version ?? null,
    outcome: rec.outcome || '', note: rec.note || '', url: rec.url || '',
  })
  jumpStage.value = ''
  jumpDate.value = todayStr()
  showForm.value = true
}

function onFormResumeChange() {
  form.resume_version = formResume.value ? formResume.value.current_version : null
}

async function submitForm() {
  if (!form.company.trim() || saving.value) return
  saving.value = true
  try {
    const version = form.resume_id ? (form.resume_version ?? formResume.value?.current_version ?? null) : null
    const payload: Record<string, unknown> = {
      company: form.company.trim(),
      position: form.position.trim(),
      channel: form.channel,
      applied_at: form.applied_at || todayStr(),
      resume_id: form.resume_id,
      resume_version: version,
      note: form.note.trim(),
      url: form.url.trim(),
    }
    if (editingId.value) {
      payload.outcome = form.outcome
      if (editingDraft.value) payload.needs_review = false
      await api.updateApplication(editingId.value, payload)
      emit('toast', '已保存修改')
    } else {
      await api.createApplication(payload)
      emit('toast', `已记录投递：${payload.company}`)
    }
    showForm.value = false
    await loadAll()
    await loadOptions()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    saving.value = false
  }
}

async function doJump() {
  if (!editingId.value || !jumpStage.value) return
  try {
    const rec = await api.advanceApplication(editingId.value, { stage: jumpStage.value, date: jumpDate.value })
    emit('toast', `已补录阶段：${rec.highest_stage_label}`)
    showForm.value = false
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

// ---------- 列表操作 ----------
async function advance(a: ApplicationRecord) {
  if (!a.next_stage) return
  try {
    const rec = await api.advanceApplication(a.id, { stage: a.next_stage })
    emit('toast', rec.outcome === 'offer'
      ? `${rec.company}：已标记为 Offer`
      : `${rec.company}：已推进到「${rec.highest_stage_label}」`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function fail(a: ApplicationRecord) {
  if (!a.next_stage) return
  if (!confirm(`确定把「${a.company || a.position}」标记为「${a.next_stage_label}未通过」？`)) return
  try {
    const rec = await api.failApplication(a.id)
    emit('toast', `${rec.company}：已标记为「${rec.status_label}」`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function reopen(a: ApplicationRecord) {
  try {
    await api.updateApplication(a.id, { outcome: '' })
    emit('toast', `${a.company}：已恢复为进行中（未通过记录已清除）`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function remove(a: ApplicationRecord) {
  if (!confirm(`确定删除「${a.company || a.position}」这笔投递记录？阶段记录会一并删除。`)) return
  try {
    await api.deleteApplication(a.id)
    emit('toast', '已删除投递记录')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

// ---------- 截屏识别 ----------
function startCapture() {
  if (capturing.value || countdown.value > 0) return
  countdown.value = 3
  emit('toast', '3 秒后截屏：请立即切换到招聘页面或招聘邮件')
  window.clearInterval(cdTimer)
  cdTimer = window.setInterval(async () => {
    countdown.value -= 1
    if (countdown.value <= 0) {
      window.clearInterval(cdTimer)
      countdown.value = 0
      await doCapture()
    }
  }, 1000)
}

async function doCapture() {
  capturing.value = true
  try {
    const res = await api.captureApplication()
    await loadAll()
    const d = res.draft
    if (d.kind === 'update') {
      const p = d.proposal
      emit('toast', p?.possible
        ? `已识别为状态更新：${d.company || '?'} → ${p.text}`
        : `已识别为状态更新：${d.company || '?'}（${p?.reason || '请到草稿区核对'}）`)
    } else {
      emit('toast', `已生成草稿：${d.company || '未识别公司'} · ${d.position || '未识别岗位'}，请在顶部核对确认`)
    }
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    capturing.value = false
  }
}

// ---------- 状态更新草稿（对应已有投递，或自动新建后应用） ----------
function stageOptionsFor(d: ApplicationRecord) {
  const p = d.proposal
  const all = options.value.stages
  let list = all
  const m = p?.matched
  if (m) {
    const idx = stageOrder.value.indexOf(m.highest_stage)
    list = all.slice(idx + 1)
  }
  if (p?.action === 'invite') {
    list = list.filter(s => ['written', 'interview1', 'interview2', 'final'].includes(s.key))
  }
  return list
}

function draftConfirmLabel(d: ApplicationRecord): string {
  const p = d.proposal
  if (!p) return '确认'
  const create = !p.matched
  if (p.action === 'fail') return create ? '新建并标记未通过' : '确认未通过'
  if (p.action === 'invite') return create ? '新建并记邀约' : '确认记邀约'
  return create ? '新建并推进' : '确认推进'
}

async function patchUpdateDraft(d: ApplicationRecord, patch: Record<string, unknown>) {
  try {
    await api.updateApplication(d.id, patch)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function confirmUpdateDraft(d: ApplicationRecord) {
  try {
    const rec = await api.updateApplication(d.id, { needs_review: false })
    emit('toast', `已更新：${rec.company}${rec.position ? ' · ' + rec.position : ''} → ${rec.stage_text}`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function demoteToNew(d: ApplicationRecord) {
  try {
    await api.updateApplication(d.id, { kind: 'new', signal_action: '', signal_stage: '' })
    emit('toast', '已改为「新增投递」草稿，请核对字段')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function onDraftResume(d: ApplicationRecord) {
  const r = options.value.resumes.find(x => x.id === d.resume_id)
  d.resume_version = r ? r.current_version : null
}

async function confirmDraft(d: ApplicationRecord) {
  try {
    const r = d.resume_id ? options.value.resumes.find(x => x.id === d.resume_id) : null
    const version = r ? (d.resume_version ?? r.current_version) : null
    await api.updateApplication(d.id, {
      company: d.company.trim(),
      position: d.position.trim(),
      channel: d.channel,
      applied_at: d.applied_at || todayStr(),
      resume_id: d.resume_id,
      resume_version: version,
      needs_review: false,
    })
    emit('toast', `已确认入库：${d.company || d.position || '草稿'}`)
    await loadAll()
    await loadOptions()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function discardDraft(d: ApplicationRecord) {
  try {
    await api.deleteApplication(d.id)
    emit('toast', '已丢弃草稿')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

// ---------- CSV ----------
function exportCsv() {
  const a = document.createElement('a')
  a.href = '/api/applications/export.csv'
  a.download = 'applications.csv'
  document.body.appendChild(a)
  a.click()
  a.remove()
}

async function onCsvFile(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const text = await file.text()
    const res = await api.importApplications(text)
    let msg = `CSV 导入完成：新增 ${res.imported} 条，跳过重复 ${res.skipped} 条`
    if (res.errors.length) msg += `；${res.errors.length} 条提示：${res.errors[0]}`
    emit('toast', msg, res.imported === 0 && res.errors.length > 0)
    await loadAll()
    await loadOptions()
  } catch (err) {
    emit('toast', String(err), true)
  } finally {
    input.value = ''
  }
}

function onRemoteNavigate(ev: Event) {
  const detail = (ev as CustomEvent<{ tab?: string }>).detail
  if (detail?.tab === 'apps') {
    loadAll()
  }
}

onMounted(async () => {
  await loadOptions()
  await loadAll()
  pollTimer = window.setInterval(pollDrafts, 5000)
  window.addEventListener('career-hub:navigate', onRemoteNavigate)
})

onBeforeUnmount(() => {
  window.clearInterval(pollTimer)
  window.clearInterval(cdTimer)
  window.removeEventListener('career-hub:navigate', onRemoteNavigate)
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>投递追踪</h2>
        <p>跟进招聘进度，比较不同简历版本的初筛通过率。</p>
      </div>
      <div class="row app-actions">
        <button class="btn primary" @click="openCreate"><HubIcon name="plus" />记一笔投递</button>
        <button class="btn" :disabled="capturing || countdown > 0" @click="startCapture">
          <HubIcon name="camera" />{{ capturing ? '识别中…' : countdown > 0 ? `倒计时 ${countdown}s…` : '截屏识别' }}
        </button>
        <button class="btn" @click="showNoticeBox = !showNoticeBox">
          {{ showNoticeBox ? '收起通知解析' : '粘贴邮件/短信更新' }}
        </button>
        <button class="btn" @click="exportCsv"><HubIcon name="download" />导出 CSV</button>
        <button class="btn" @click="fileInput?.click()"><HubIcon name="upload" />导入 CSV</button>
        <input ref="fileInput" type="file" accept=".csv,text/csv" style="display:none" @change="onCsvFile" />
      </div>
    </div>

    <p v-if="countdown > 0" class="app-capture-hint">倒计时结束将自动抓取当前屏幕并识别，请现在切到招聘页面 / 邮件页面…</p>

    <div v-if="showNoticeBox" class="card" style="margin-bottom:14px">
      <div class="side-head">
        <h3 class="card-title" style="margin:0">粘贴笔试 / 面试邀约或感谢信文本</h3>
        <button class="btn ghost sm" @click="showNoticeBox = false">关闭</button>
      </div>
      <textarea
        v-model="noticeText"
        class="textarea"
        rows="4"
        style="margin-top:8px"
        placeholder="直接粘贴招聘邮件、短信或微信通知全文（如「【XX科技】您好，邀请您参加一面…」），自动识别公司与阶段生成状态更新草稿"
      />
      <div class="row" style="margin-top:8px;justify-content:flex-end;gap:8px">
        <button class="btn primary sm" :disabled="!noticeText.trim() || parsingNotice" @click="submitNoticeText">
          {{ parsingNotice ? '解析中…' : '解析并生成草稿' }}
        </button>
      </div>
    </div>
    <details class="muted app-shortcut-hint">
      <summary>如何用快捷键截屏识别？</summary>
      保持 Web 服务运行，另开终端运行 <code>python run.py hotkey</code>，在招聘页面按 <kbd>Ctrl + Alt + J</kbd> 生成投递草稿。
    </details>

    <!-- 待确认草稿 -->
    <div v-if="drafts.length" class="card app-drafts">
      <h3 class="card-title">
        待确认草稿（{{ drafts.length }}）
        <span class="muted" style="font-weight:400;font-size:12px;margin-left:6px">截屏识别生成，可能是新投递，也可能是已有投递的状态更新；核对后再确认，确认前不计入统计</span>
      </h3>
      <div v-for="d in drafts" :key="d.id" class="app-draft-item" :class="{ 'is-update': d.kind === 'update' }">
        <!-- 状态更新草稿：对应已有投递 -->
        <template v-if="d.kind === 'update' && d.proposal">
          <div class="row app-update-title">
            <span class="chip amber">状态更新</span>
            <span class="muted">识别到「{{ d.signal_label || '状态变化' }}」，{{ d.proposal.action === 'invite' ? '记为待参加邀约（不算通过）' : '不是新投递' }}</span>
          </div>
          <div class="row" style="align-items:flex-end">
            <div class="field" style="min-width:150px">
              <label>公司</label>
              <input v-model="d.company" class="input" list="app-draft-companies"
                     @change="patchUpdateDraft(d, { company: d.company.trim(), position: d.position.trim() })" />
            </div>
            <div class="field" style="min-width:160px">
              <label>岗位</label>
              <input v-model="d.position" class="input"
                     @change="patchUpdateDraft(d, { company: d.company.trim(), position: d.position.trim() })" />
            </div>
            <div class="field" style="min-width:140px">
              <label>更新动作</label>
              <select v-model="d.proposal.action" class="select"
                      @change="patchUpdateDraft(d, { signal_action: d.proposal?.action || '' })">
                <option value="invite">记录邀约（待面试）</option>
                <option value="advance">推进阶段（已通过）</option>
                <option value="fail">标记未通过</option>
              </select>
            </div>
            <div v-if="d.proposal.action === 'advance' || d.proposal.action === 'invite'" class="field" style="min-width:150px">
              <label>{{ d.proposal.action === 'invite' ? '邀约的阶段' : '推进到的阶段' }}</label>
              <select v-model="d.proposal.stage" class="select"
                      @change="patchUpdateDraft(d, { signal_stage: d.proposal?.stage || '' })">
                <option value="">请选择</option>
                <option v-for="s in stageOptionsFor(d)" :key="s.key" :value="s.key">{{ s.label }}</option>
              </select>
            </div>
          </div>
          <div v-if="d.proposal.matched" class="app-update-match">
            匹配到已有投递：<b>{{ d.proposal.matched.company }} · {{ d.proposal.matched.position || '（未填岗位）' }}</b>
            <span class="muted">（投递于 {{ d.proposal.matched.applied_at || '—' }} · 当前：{{ d.proposal.matched.stage_text }}）</span>
          </div>
          <div v-if="d.proposal.possible" class="app-update-proposal">✓ {{ d.proposal.text }}</div>
          <div v-else class="app-dup-hint">⚠ {{ d.proposal.reason || d.proposal.text }}</div>
          <div class="row app-draft-actions">
            <span class="muted">来源：截屏识别 · {{ d.created_at }}</span>
            <span style="flex:1"></span>
            <button v-if="!d.proposal.matched && !d.proposal.possible" class="btn sm" @click="demoteToNew(d)">改为新增投递</button>
            <button class="btn sm" @click="discardDraft(d)">丢弃</button>
            <button class="btn sm primary" :disabled="!d.proposal.possible" @click="confirmUpdateDraft(d)">
              {{ draftConfirmLabel(d) }}
            </button>
          </div>
        </template>
        <!-- 新投递草稿 -->
        <template v-else>
        <div class="row">
          <div class="field" style="min-width:160px">
            <label>公司</label>
            <input v-model="d.company" class="input" list="app-draft-companies" placeholder="待补充公司" />
          </div>
          <div class="field" style="min-width:180px">
            <label>岗位</label>
            <input v-model="d.position" class="input" placeholder="待补充岗位" />
          </div>
          <div class="field" style="min-width:120px">
            <label>渠道</label>
            <select v-model="d.channel" class="select">
              <option value="">未识别</option>
              <option v-for="c in options.channels" :key="c" :value="c">{{ c }}</option>
            </select>
          </div>
          <div class="field" style="min-width:140px">
            <label>投递日期</label>
            <input type="date" v-model="d.applied_at" class="input" />
          </div>
          <div class="field" style="min-width:150px">
            <label>简历</label>
            <select v-model="d.resume_id" class="select" @change="onDraftResume(d)">
              <option value="">未绑定</option>
              <option v-for="r in options.resumes" :key="r.id" :value="r.id">{{ r.title }}</option>
            </select>
          </div>
          <div class="field" style="min-width:120px">
            <label>版本</label>
            <select v-model="d.resume_version" class="select" :disabled="!d.resume_id">
              <option :value="null">当前</option>
              <option v-for="v in versionsOf(d.resume_id)" :key="v.version" :value="v.version">v{{ v.version }} · {{ v.note || '无备注' }}</option>
            </select>
          </div>
        </div>
        <div class="row app-draft-actions">
          <span class="muted">来源：{{ d.source === 'screen_ocr' ? '截屏识别' : d.source }} · {{ d.created_at }}</span>
          <span v-if="duplicateOf(d)" class="app-dup-hint">
            ⚠ 可能已在库：{{ duplicateOf(d)!.company }} · {{ duplicateOf(d)!.position }}（{{ duplicateOf(d)!.applied_at }}）
          </span>
          <span style="flex:1"></span>
          <button class="btn sm" @click="discardDraft(d)">丢弃</button>
          <button class="btn sm primary" @click="confirmDraft(d)">确认入库</button>
        </div>
        </template>
      </div>
      <datalist id="app-draft-companies">
        <option v-for="c in options.companies" :key="c" :value="c" />
      </datalist>
    </div>

    <!-- 顶部指标 -->
    <div class="stat-grid" v-if="stats">
      <div class="stat-box">
        <div class="num">{{ stats.totals.applications }}</div>
        <div class="label">投递总数</div>
      </div>
      <div class="stat-box">
        <div class="num">{{ stats.totals.screening_passed }}<small class="app-sub">{{ pct(ratio(stats.totals.screening_passed, stats.totals.applications)) }}</small></div>
        <div class="label">初筛通过（占比）</div>
      </div>
      <div class="stat-box">
        <div class="num">{{ stats.totals.interview_reached }}<small class="app-sub">{{ pct(ratio(stats.totals.interview_reached, stats.totals.applications)) }}</small></div>
        <div class="label">进入面试（占比）</div>
      </div>
      <div class="stat-box">
        <div class="num">{{ stats.totals.offer }}<small class="app-sub">{{ pct(ratio(stats.totals.offer, stats.totals.applications)) }}</small></div>
        <div class="label">Offer（占比）</div>
      </div>
      <div class="stat-box">
        <div class="num">{{ stats.totals.active }}</div>
        <div class="label">进行中<template v-if="stats.totals.stale"> · 停滞 {{ stats.totals.stale }}</template></div>
      </div>
    </div>

    <!-- 调整建议 -->
    <div v-if="stats && stats.suggestions.length" class="card app-suggest-card">
      <h3 class="card-title">针对性调整建议</h3>
      <div v-for="(s, i) in stats.suggestions" :key="i" class="app-sug" :class="'lv-' + s.level">
        <div class="app-sug-head">
          <span class="app-sug-tag">{{ s.level === 'high' ? '重点' : s.level === 'mid' ? '建议' : '提示' }}</span>
          <b>{{ s.title }}</b>
        </div>
        <div class="app-sug-detail">{{ s.detail }}</div>
        <ul class="app-sug-actions">
          <li v-for="(a, j) in s.actions" :key="j">{{ a }}</li>
        </ul>
      </div>
    </div>

    <!-- 漏斗 + 版本效果 -->
    <div class="app-grid-2" v-if="stats">
      <div class="card">
        <h3 class="card-title">投递漏斗</h3>
        <div v-for="f in stats.funnel" :key="f.stage" class="app-funnel-row">
          <div class="app-funnel-label">{{ f.label }}</div>
          <div class="app-funnel-track"><div class="app-funnel-fill" :style="{ width: barWidth(f) }"></div></div>
          <div class="app-funnel-num">
            {{ f.reached }} 份<span v-if="f.stage !== 'applied'" class="muted"> · {{ pct(f.from_prev) }}</span>
          </div>
        </div>
        <div v-if="stats.bottleneck.found" class="muted" style="margin-top:10px;font-size:12px">
          最大流失：{{ stats.bottleneck.from_label }} → {{ stats.bottleneck.to_label }}
          （{{ stats.bottleneck.dropped }} 份未通过，{{ pct(stats.bottleneck.drop_rate || 0) }}）；百分比为相对上一阶段
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">按简历版本看初筛通过率</h3>
        <div v-if="!stats.by_version.length" class="empty">还没有投递记录</div>
        <table v-else class="app-table">
          <thead>
            <tr><th>简历版本</th><th>投递</th><th>初筛通过</th><th>通过率</th><th>进面</th><th>Offer</th></tr>
          </thead>
          <tbody>
            <tr v-for="g in stats.by_version" :key="g.label">
              <td>
                <div>{{ g.label }} <span v-if="g.is_current" class="chip blue">当前</span></div>
                <div class="muted app-cell-sub">{{ g.version_note || '—' }}</div>
              </td>
              <td>{{ g.applications }}</td>
              <td>{{ g.screening_passed }}</td>
              <td><b :class="rateClass(g)">{{ g.applications ? pct(g.screening_rate) : '—' }}</b></td>
              <td>{{ g.interview_reached }}</td>
              <td>{{ g.offer }}</td>
            </tr>
          </tbody>
        </table>
        <div class="muted" style="margin-top:8px;font-size:12px">
          每个版本至少投 2–3 份再比较；样本少时通过率波动大，建议结合建议区一起看
        </div>
      </div>
    </div>

    <!-- 渠道 / 月度 -->
    <div class="app-grid-2" v-if="stats && stats.by_channel.length">
      <div class="card">
        <h3 class="card-title">渠道效果</h3>
        <table class="app-table">
          <thead><tr><th>渠道</th><th>投递</th><th>初筛通过</th><th>通过率</th><th>进面</th><th>Offer</th></tr></thead>
          <tbody>
            <tr v-for="c in stats.by_channel" :key="c.channel">
              <td>{{ c.channel }}</td>
              <td>{{ c.applications }}</td>
              <td>{{ c.screening_passed }}</td>
              <td>{{ c.applications ? pct(c.screening_rate) : '—' }}</td>
              <td>{{ c.interview_reached }}</td>
              <td>{{ c.offer }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="card">
        <h3 class="card-title">按月投递</h3>
        <table class="app-table">
          <thead><tr><th>月份</th><th>投递</th><th>初筛通过</th><th>进面</th><th>Offer</th></tr></thead>
          <tbody>
            <tr v-for="m in stats.by_month" :key="m.month">
              <td>{{ m.month }}</td>
              <td>{{ m.applications }}</td>
              <td>{{ m.screening_passed }}</td>
              <td>{{ m.interview_reached }}</td>
              <td>{{ m.offer }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 投递记录列表 -->
    <div class="card app-list-card">
      <div class="app-list-head">
        <h3 class="card-title" style="margin:0">投递记录（{{ items.length }}）</h3>
        <div class="row app-filter-row">
          <div class="filter-tabs">
            <button v-for="f in filters" :key="f.key" class="tab-chip" :aria-pressed="statusFilter === f.key"
                    @click="statusFilter = f.key">
              {{ f.label }}<span class="app-count">{{ countFor(f.key) }}</span>
            </button>
          </div>
          <input v-model="q" type="search" aria-label="搜索投递记录" class="input app-search" placeholder="搜公司 / 岗位 / 备注" />
        </div>
      </div>

      <div v-if="!items.length" class="empty">
        {{ allItems.length ? '没有符合筛选条件的投递记录' : '还没有投递记录。点右上角「记一笔投递」，或用截屏识别自动生成草稿。' }}
      </div>
      <div v-else class="app-table-wrap">
        <table class="app-table app-main-table">
          <thead>
            <tr>
              <th>公司 / 岗位</th>
              <th>渠道</th>
              <th>投递日期</th>
              <th>简历版本</th>
              <th>进度</th>
              <th>状态</th>
              <th style="text-align:right">操作</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="a in items" :key="a.id">
            <tr :class="{ 'is-stale': a.stale, 'app-row-open': expandedIds.has(a.id) }">
              <td>
                <div class="app-co">{{ a.company || '（未填公司）' }}</div>
                <div class="muted app-cell-sub">{{ a.position || '—' }}</div>
              </td>
              <td>{{ a.channel || '—' }}</td>
              <td style="white-space:nowrap">{{ a.applied_at || '—' }}</td>
              <td>
                <div>{{ a.resume_label }}</div>
                <div v-if="a.note" class="muted app-cell-sub">{{ a.note }}</div>
              </td>
              <td>
                <div class="app-stage" :class="{ 'app-fail-text': a.outcome === 'rejected', 'app-offer-text': a.outcome === 'offer' }">
                  {{ a.stage_text }}
                </div>
                <div v-if="a.stale" class="app-stale">停滞 {{ a.days_since_last }} 天</div>
                <button class="app-tl-toggle" :class="{ open: expandedIds.has(a.id) }"
                        :aria-expanded="expandedIds.has(a.id)" @click="toggleTimeline(a.id)">
                  {{ expandedIds.has(a.id) ? '▴ 收起时间线' : `▾ 时间线（${timelines[a.id]?.length || 0}）` }}
                </button>
              </td>
              <td><span class="chip" :class="statusClass(a)">{{ a.status_label }}</span></td>
              <td class="app-ops">
                <template v-if="a.outcome === '' && a.next_stage">
                  <button class="btn sm primary" @click="advance(a)">
                    {{ a.invited_stage && a.invited_stage === a.next_stage ? a.next_stage_label + '通过' : '推进到' + a.next_stage_label }}
                  </button>
                  <button class="btn sm" @click="fail(a)">未通过</button>
                </template>
                <button v-else-if="a.outcome === 'rejected' || a.outcome === 'withdrawn'" class="btn sm" @click="reopen(a)">恢复进行中</button>
                <button class="btn sm" @click="toggleRelatedPosts(a)">
                  {{ postsOpenId === a.id ? '收起面经' : '面经' }}
                </button>
                <button class="btn sm" @click="openEdit(a)">编辑</button>
                <button class="btn sm danger" @click="remove(a)">删除</button>
              </td>
            </tr>
            <tr v-if="postsOpenId === a.id" class="app-tl-row">
              <td colspan="7">
                <div class="app-tl">
                  <div class="app-tl-head">
                    <span class="app-tl-title">「{{ a.company }}」关联面经（知识库）</span>
                    <span class="muted">共 {{ relatedPostsMap[a.id]?.total ?? 0 }} 篇</span>
                  </div>
                  <div v-if="relatedPostsMap[a.id]?.loading" class="muted" style="padding:8px 0">正在检索知识库…</div>
                  <div v-else-if="!relatedPostsMap[a.id]?.items.length" class="muted" style="padding:8px 0">
                    知识库中暂无「{{ a.company }}」相关面经，可在「面经库」抓帖子后自动关联。
                  </div>
                  <div v-else style="display:flex;flex-direction:column;gap:8px;margin-top:6px">
                    <div v-for="p in relatedPostsMap[a.id].items" :key="p.post_id" style="padding:8px 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface)">
                      <div class="row" style="justify-content:space-between;gap:8px">
                        <a v-if="p.url" :href="p.url" target="_blank" rel="noopener noreferrer" style="font-weight:600">{{ p.title }}</a>
                        <strong v-else>{{ p.title }}</strong>
                        <span class="muted" style="font-size:11.5px;white-space:nowrap">{{ p.content_type }} · {{ (p.created_at || '').slice(0, 10) }}</span>
                      </div>
                      <div v-if="p.excerpt" class="muted" style="font-size:12px;margin-top:4px">{{ p.excerpt }}</div>
                      <div v-if="p.tech_stack.length" style="display:flex;flex-wrap:wrap;gap:4px;margin-top:6px">
                        <span v-for="t in p.tech_stack" :key="t" class="chip" style="font-size:11px">{{ t }}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </td>
            </tr>
            <tr v-if="expandedIds.has(a.id)" class="app-tl-row">
              <td colspan="7">
                <div class="app-tl">
                  <div class="app-tl-head">
                    <span class="app-tl-title">投递时间线</span>
                    <span class="muted">
                      共 {{ timelines[a.id]?.length || 0 }} 步 · 投递 {{ a.applied_at || '—' }} · 最近进展 {{ a.last_activity || '—' }}
                    </span>
                  </div>
                  <div class="app-tl-list">
                    <div v-for="(n, i) in timelines[a.id]" :key="i" class="app-tl-item" :class="'is-' + n.result">
                      <span class="app-tl-date">{{ n.date || '—' }}</span>
                      <span class="app-tl-dot"></span>
                      <span class="app-tl-body">
                        <span class="app-tl-label">{{ n.label }}</span>
                        <span class="app-tl-tag">{{ n.tag }}</span>
                        <span v-if="n.note" class="app-tl-note">{{ n.note }}</span>
                      </span>
                    </div>
                  </div>
                  <div class="app-tl-meta">
                    记录于 {{ fmtTime(a.created_at) }} · 来源：{{ sourceLabel(a.source) }} · 简历：{{ a.resume_label }}
                    <template v-if="a.channel"> · 渠道：{{ a.channel }}</template>
                    <template v-if="a.url"> · <a :href="a.url" target="_blank" rel="noopener noreferrer">投递链接</a></template>
                  </div>
                </div>
              </td>
            </tr>
            </template>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 新增 / 编辑弹窗 -->
    <div v-if="showForm" class="modal-mask" @click.self="showForm = false">
      <div class="modal">
        <div class="modal-head">
          <h3>{{ editingId ? '编辑投递记录' : '记一笔投递' }}</h3>
          <button class="btn sm" @click="showForm = false">✕</button>
        </div>
        <div class="row" style="margin-bottom:12px">
          <div class="field" style="flex:1.2">
            <label>公司 *</label>
            <input v-model="form.company" class="input" list="app-company-list" placeholder="如：字节跳动" />
            <datalist id="app-company-list"><option v-for="c in options.companies" :key="c" :value="c" /></datalist>
          </div>
          <div class="field" style="flex:1">
            <label>岗位</label>
            <input v-model="form.position" class="input" placeholder="如：后端开发工程师（实习）" />
          </div>
        </div>
        <div class="row" style="margin-bottom:12px">
          <div class="field" style="min-width:120px">
            <label>渠道</label>
            <select v-model="form.channel" class="select">
              <option value="">未填</option>
              <option v-for="c in options.channels" :key="c" :value="c">{{ c }}</option>
            </select>
          </div>
          <div class="field" style="min-width:140px">
            <label>投递日期</label>
            <input type="date" v-model="form.applied_at" class="input" />
          </div>
          <div class="field" style="min-width:170px">
            <label>使用的简历</label>
            <select v-model="form.resume_id" class="select" @change="onFormResumeChange">
              <option value="">不绑定（不计入版本对比）</option>
              <option v-for="r in options.resumes" :key="r.id" :value="r.id">{{ r.title }}（当前 v{{ r.current_version }}）</option>
            </select>
          </div>
          <div class="field" style="min-width:140px">
            <label>版本</label>
            <select v-model="form.resume_version" class="select" :disabled="!form.resume_id">
              <option :value="null">当前版本</option>
              <option v-for="v in formVersions" :key="v.version" :value="v.version">v{{ v.version }} · {{ v.note || '无备注' }}</option>
            </select>
          </div>
        </div>
        <div class="row" style="margin-bottom:12px" v-if="editingId">
          <div class="field" style="min-width:140px">
            <label>结果状态</label>
            <select v-model="form.outcome" class="select">
              <option value="">进行中</option>
              <option value="offer">已拿 Offer</option>
              <option value="rejected">未通过</option>
              <option value="withdrawn">已放弃</option>
            </select>
          </div>
          <div class="field">
            <label>链接（可选）</label>
            <input v-model="form.url" class="input" placeholder="职位 / 投递链接" />
          </div>
        </div>
        <div class="field" style="margin-bottom:12px">
          <label>备注</label>
          <textarea v-model="form.note" class="textarea" rows="2" style="min-height:56px" placeholder="内推码 / 部门 / 后续安排…"></textarea>
        </div>

        <div v-if="editingId && editingRecord" class="app-events-box">
          <span class="app-events-title">阶段记录（可跳级补录，例如免笔试直接一面）</span>
          <div v-for="e in editingRecord.events" :key="e.id" class="app-event-line">
            <span class="app-event-dot" :class="{ failed: e.result === 'failed' }"></span>
            {{ stageLabel(e.stage) }} · {{ e.result === 'failed' ? '未通过' : '已通过' }} · {{ e.happened_at || '—' }}
            <span v-if="e.note" class="muted">· {{ e.note }}</span>
          </div>
          <div class="row" v-if="jumpStages.length" style="margin-top:10px;align-items:flex-end">
            <div class="field" style="max-width:190px">
              <label>补录到达阶段</label>
              <select v-model="jumpStage" class="select">
                <option value="">选择阶段</option>
                <option v-for="s in jumpStages" :key="s.key" :value="s.key">{{ s.label }}</option>
              </select>
            </div>
            <div class="field" style="max-width:170px">
              <label>发生日期</label>
              <input type="date" v-model="jumpDate" class="input" />
            </div>
            <button class="btn" :disabled="!jumpStage" @click="doJump">补录阶段</button>
          </div>
        </div>

        <div class="row" style="margin-top:16px;justify-content:flex-end">
          <button class="btn" @click="showForm = false">取消</button>
          <button class="btn primary" :disabled="saving || !form.company.trim()" @click="submitForm">
            {{ saving ? '保存中…' : editingId ? '保存修改' : '添加投递' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
