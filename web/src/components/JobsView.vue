<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import type {
  AutofillProfile, AutofillProfileField, AutofillResult, BlockedCompany, JobApplyAssist, JobItem,
  JobRecommendations, JobSource, JobsSchedule, Resume,
} from '../types'
import HubIcon from './HubIcon.vue'

const emit = defineEmits<{ toast: [msg: string, err?: boolean]; openAutofill: [] }>()

const sources = ref<JobSource[]>([])
const recs = ref<JobRecommendations>({
  items: [], total: 0,
  stats: { total_collected: 0, blocked_companies: 0, dedup_applied: 0, dedup_blocked: 0 },
})
const JOBS_FILTER_KEY = 'career_hub_jobs_filters_v1'
function loadSavedJobFilters(): Record<string, any> {
  try {
    return JSON.parse(localStorage.getItem(JOBS_FILTER_KEY) || '{}') || {}
  } catch {
    return {}
  }
}
const _savedJob = loadSavedJobFilters()
const blocked = ref<BlockedCompany[]>([])
const query = ref<string>(typeof _savedJob.query === 'string' ? _savedJob.query : '')
const filterLocations = ref<string[]>(Array.isArray(_savedJob.filterLocations) ? _savedJob.filterLocations : [])
const filterIndustries = ref<string[]>(Array.isArray(_savedJob.filterIndustries) ? _savedJob.filterIndustries : [])
const filterJobTypes = ref<string[]>(Array.isArray(_savedJob.filterJobTypes) ? _savedJob.filterJobTypes : [])
const filterSourceIds = ref<string[]>(Array.isArray(_savedJob.filterSourceIds) ? _savedJob.filterSourceIds : [])
const onlyReferral = ref<boolean>(Boolean(_savedJob.onlyReferral))
const onlyHasUrl = ref<boolean>(Boolean(_savedJob.onlyHasUrl))
const sortBy = ref<'latest' | 'match'>(_savedJob.sortBy === 'match' ? 'match' : 'latest')
watch(
  [query, filterLocations, filterIndustries, filterJobTypes, filterSourceIds, onlyReferral, onlyHasUrl, sortBy],
  () => {
    try {
      localStorage.setItem(JOBS_FILTER_KEY, JSON.stringify({
        query: query.value,
        filterLocations: filterLocations.value,
        filterIndustries: filterIndustries.value,
        filterJobTypes: filterJobTypes.value,
        filterSourceIds: filterSourceIds.value,
        onlyReferral: onlyReferral.value,
        onlyHasUrl: onlyHasUrl.value,
        sortBy: sortBy.value,
      }))
    } catch { /* ignore */ }
  },
  { deep: true },
)
function toggleMulti(list: string[], val: string) {
  const idx = list.indexOf(val)
  if (idx >= 0) list.splice(idx, 1)
  else list.push(val)
  loadAll()
}
function addMultiFromSelect(list: string[], event: Event) {
  const sel = event.target as HTMLSelectElement
  const val = sel.value
  if (val && !list.includes(val)) {
    list.push(val)
    loadAll()
  }
  sel.value = ''
}
const hasJobFilter = computed(() => Boolean(
  query.value.trim() || filterLocations.value.length || filterIndustries.value.length || filterJobTypes.value.length || filterSourceIds.value.length || onlyReferral.value || onlyHasUrl.value
))
function clearJobFilters() {
  query.value = ''
  filterLocations.value = []
  filterIndustries.value = []
  filterJobTypes.value = []
  filterSourceIds.value = []
  onlyReferral.value = false
  onlyHasUrl.value = false
  sortBy.value = 'latest'
  loadAll()
}
const busy = ref(false)
const showAdd = ref(false)
const showSchedule = ref(false)
const schedSaving = ref(false)
const schedRunning = ref(false)
const jobsSched = ref<JobsSchedule>({
  enabled: false,
  interval_minutes: 180,
  sync_docs: true,
  last_run_at: '',
  last_status: '',
  last_summary: '',
  next_run_at: '',
  running: false,
})
const sourceForm = ref({ name: '', url: '', kind: 'auto' })
const docsUrl = ref('https://docs.qq.com/smartsheet/DZkdPVGtGb1ZvaG5R?tab=t00i2h')
const assist = ref<JobApplyAssist | null>(null)
const registerForm = ref({ channel: '官网', applied_at: '', note: '' })
const openingBrowser = ref(false)
const filling = ref(false)
const autofillResult = ref<AutofillResult | null>(null)

// 填表资料
const profile = ref<AutofillProfile | null>(null)
const profileFields = ref<AutofillProfileField[]>([])
const profileReady = ref(false)
const showProfile = ref(false)
const profileForm = ref<Record<string, any>>(emptyProfile())
const customText = ref('')
const resumes = ref<Resume[]>([])
const savingProfile = ref(false)

function emptyProfile(): AutofillProfile {
  return {
    name: '', gender: '', phone: '', email: '', birthday: '', political_status: '',
    school: '', major: '', degree: '', graduation_year: '', target_city: '', current_city: '',
    target_position: '', referral_code: '', available_time: '', github: '',
    resume_id: '', custom_fields: {},
  }
}

const groupedFields = computed(() => {
  const out: Array<{ name: string; fields: AutofillProfileField[] }> = []
  for (const f of profileFields.value) {
    let g = out.find(x => x.name === f.group)
    if (!g) {
      g = { name: f.group, fields: [] }
      out.push(g)
    }
    g.fields.push(f)
  }
  return out
})

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

function fmtTime(s: string | null | undefined): string {
  if (!s) return '—'
  return s.replace('T', ' ').slice(0, 16)
}

/** 信息源地址展示：http(s) 原样显示；本地文件只显示文件名（完整路径放 title，截图/投屏时不暴露本机目录）。 */
function sourceUrlLabel(url: string): string {
  const raw = (url || '').trim()
  if (!raw) return ''
  if (/^(https?:|file:)/i.test(raw)) return raw
  const parts = raw.split(/[\\/]/).filter(Boolean)
  return parts.length ? `本地文件 · ${parts[parts.length - 1]}` : raw
}

function fmtInterval(min: number): string {
  if (min >= 1440 && min % 1440 === 0) return `每 ${min / 1440} 天`
  if (min >= 60 && min % 60 === 0) return `每 ${min / 60} 小时`
  return `每 ${min} 分钟`
}

async function loadSchedule() {
  try {
    const all = await api.getSchedules()
    jobsSched.value = all.jobs
  } catch {
    // 定时配置读取失败不影响职位列表
  }
}

async function saveSchedule() {
  schedSaving.value = true
  try {
    const updated = await api.updateJobsSchedule({
      enabled: jobsSched.value.enabled,
      interval_minutes: jobsSched.value.interval_minutes,
      sync_docs: jobsSched.value.sync_docs,
    })
    jobsSched.value = updated
    emit('toast', updated.enabled
      ? `已开启职位推荐定时更新（${fmtInterval(updated.interval_minutes)}）`
      : '已关闭职位推荐定时更新')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    schedSaving.value = false
  }
}

async function runScheduleNow() {
  schedRunning.value = true
  try {
    const updated = await api.runScheduleNow('jobs') as JobsSchedule
    jobsSched.value = updated
    emit('toast', `定时更新已执行：${updated.last_summary}`, updated.last_status === 'error')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    schedRunning.value = false
  }
}

async function loadAll() {
  try {
    const [s, r, b] = await Promise.all([
      api.jobSources(),
      api.jobRecommendations({
        q: query.value.trim(),
        location: filterLocations.value.join(','),
        industry: filterIndustries.value.join(','),
        job_type: filterJobTypes.value.join(','),
        source_id: filterSourceIds.value.join(','),
        has_referral: onlyReferral.value,
        has_url: onlyHasUrl.value,
        sort: sortBy.value,
      }),
      api.blockedCompanies(),
    ])
    sources.value = s.items
    recs.value = r
    blocked.value = b.items
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function loadProfile() {
  try {
    const res = await api.autofillProfile()
    profileFields.value = res.fields
    profile.value = res.profile
    profileReady.value = res.ready
  } catch {
    // 资料读取失败不影响职位列表
  }
}

function parseCustomFields(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of text.split(/\r?\n/)) {
    const t = line.trim()
    if (!t) continue
    const m = t.match(/^([^=:：]+)[=:：](.*)$/)
    if (!m) continue
    const k = m[1].trim()
    const v = m[2].trim()
    if (k && v) out[k] = v
  }
  return out
}

function formatCustomFields(cf: Record<string, string> | undefined): string {
  return Object.entries(cf || {}).map(([k, v]) => `${k}=${v}`).join('\n')
}

async function openProfile() {
  const src = profile.value || emptyProfile()
  profileForm.value = { ...src, custom_fields: { ...(src.custom_fields || {}) } }
  customText.value = formatCustomFields(src.custom_fields)
  showProfile.value = true
  if (!resumes.value.length) {
    try {
      resumes.value = await api.listResumes()
    } catch {
      // 简历列表失败不阻塞资料填写
    }
  }
}

async function saveProfile() {
  if (savingProfile.value) return
  savingProfile.value = true
  try {
    const payload = {
      ...profileForm.value,
      custom_fields: parseCustomFields(customText.value),
    }
    const res = await api.saveAutofillProfile(payload)
    profile.value = res.profile
    profileFields.value = res.fields
    profileReady.value = res.ready
    if (assist.value) assist.value = { ...assist.value, autofill_ready: res.ready }
    showProfile.value = false
    emit('toast', res.ready ? '填表资料已保存' : '已保存，但至少填写姓名/手机号/邮箱才能一键填表')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    savingProfile.value = false
  }
}

async function addSource() {
  if (!sourceForm.value.name.trim() || !sourceForm.value.url.trim()) {
    emit('toast', '请填写来源名称与地址', true)
    return
  }
  busy.value = true
  try {
    const src = await api.addJobSource({ ...sourceForm.value })
    sourceForm.value = { name: '', url: '', kind: 'auto' }
    showAdd.value = false
    emit('toast', '信息源已添加，正在拉取…')
    const res = await api.fetchJobSource(src.id)
    emit('toast', `${res.source}：新增 ${res.added} 条，重复 ${res.duplicate} 条，已投去重 ${res.dedup_applied} 条，屏蔽 ${res.blocked} 条`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

async function fetchSource(id: string) {
  busy.value = true
  try {
    const res = await api.fetchJobSource(id)
    if (res.status === 'error') emit('toast', `拉取失败：${res.error}`, true)
    else emit('toast', `${res.source}：新增 ${res.added} 条，重复 ${res.duplicate} 条，屏蔽 ${res.blocked} 条`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

async function fetchAll() {
  busy.value = true
  try {
    const res = await api.fetchAllJobSources()
    const added = res.items.reduce((n, x) => n + Number(x.added || 0), 0)
    const errs = res.items.filter(x => x.status === 'error')
    emit('toast', `已拉取 ${res.items.length} 个来源，新增 ${added} 条${errs.length ? `，${errs.length} 个失败` : ''}`, errs.length > 0)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

async function syncDocs() {
  if (!docsUrl.value.trim() || busy.value) return
  busy.value = true
  emit('toast', '正在通过浏览器读取腾讯文档公开数据，约需 10 秒…')
  try {
    const res = await api.syncDocsJobs(docsUrl.value.trim())
    emit('toast', `${res.source}：解析 ${res.total} 条，新增 ${res.added} 条，重复 ${res.duplicate} 条，已投去重 ${res.dedup_applied} 条，屏蔽 ${res.blocked} 条`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

async function toggleSource(s: JobSource) {
  try {
    await api.updateJobSource(s.id, { enabled: !s.enabled })
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function removeSource(s: JobSource) {
  if (!window.confirm(`删除信息源「${s.name}」及其导入的职位？`)) return
  try {
    await api.deleteJobSource(s.id)
    emit('toast', '已删除信息源')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function search() {
  try {
    recs.value = await api.jobRecommendations(query.value)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function block(job: JobItem) {
  try {
    await api.blockCompany(job.company, '不感兴趣')
    emit('toast', `已屏蔽公司「${job.company}」，可在下方恢复`)
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function unblock(cn: string) {
  try {
    await api.unblockCompany(cn)
    emit('toast', '已恢复该公司')
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function openAssist(job: JobItem) {
  try {
    assist.value = await api.jobApplyAssist(job.id)
    autofillResult.value = null
    registerForm.value = { channel: '官网', applied_at: today(), note: '' }
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function copyText(text: string) {
  if (!text) return
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else throw new Error('clipboard api unavailable')
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    ta.remove()
  }
  emit('toast', '已复制到剪贴板')
}

async function openInBrowser() {
  if (!assist.value || openingBrowser.value) return
  openingBrowser.value = true
  try {
    const res = await api.openJobInBrowser(assist.value.job.id)
    emit('toast', `已在内置浏览器打开：${res.title || res.url}（进入填写页后点右下角「一键填表」或按 Alt+Q）`)
  } catch (e) {
    emit('toast', `${String(e)}，已改用系统浏览器打开`, true)
    if (assist.value.url) window.open(assist.value.url, '_blank', 'noopener')
  } finally {
    openingBrowser.value = false
  }
}

function noForm(r: AutofillResult): boolean {
  const controls = r.controls ?? 0
  return controls <= 1 || (r.entries.length === 0 && r.filled === 0 && r.manual.length <= 1)
}

async function autofill() {
  if (!assist.value || filling.value) return
  if (!assist.value.autofill_ready) {
    emit('toast', '请先填写「填表资料」（姓名/手机/邮箱）', true)
    await openProfile()
    return
  }
  filling.value = true
  autofillResult.value = null
  emit('toast', '正在打开招聘页并尝试填表…')
  try {
    const res = await api.autofillJob(assist.value.job.id)
    autofillResult.value = res
    if (noForm(res)) {
      emit('toast', '已打开招聘页；当前还不是填写页，进入职位填写页后点右下角浮窗或按 Alt+Q')
    } else {
      const extra = res.manual.length ? `，${res.manual.length} 项需手动` : ''
      const failed = res.failed ? `，${res.failed} 项未成功` : ''
      emit('toast', `已填 ${res.filled} 项${failed}${extra}；请核对后自行提交`)
    }
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    filling.value = false
  }
}

function openUrl(url: string) {
  if (!url) {
    emit('toast', '该职位没有招聘链接', true)
    return
  }
  window.open(url, '_blank', 'noopener')
}

async function register() {
  if (!assist.value) return
  busy.value = true
  try {
    await api.registerJobApplication(assist.value.job.id, { ...registerForm.value })
    emit('toast', `已登记「${assist.value.job.company} · ${assist.value.job.position}」到投递追踪，并自动反喂去重`)
    assist.value = null
    await loadAll()
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  loadAll()
  loadProfile()
  loadSchedule()
})
</script>

<template>
  <div class="jobs-page">
    <div class="page-head">
      <div>
        <h2>职位推荐</h2>
        <p class="muted">自定义信息源拉取，按已投递记录与公司屏蔽自动去重，按表内更新时间倒序展示。</p>
      </div>
      <div class="row">
        <button class="btn" :class="jobsSched.enabled && !showSchedule ? 'primary' : 'ghost'"
                @click="showSchedule = !showSchedule">
          {{ jobsSched.enabled ? `定时：${fmtInterval(jobsSched.interval_minutes)}` : '定时更新' }}
        </button>
        <button class="btn ghost" :disabled="busy" @click="fetchAll"><HubIcon name="download" /> 拉取全部</button>
        <button class="btn ghost" @click="emit('openAutofill')"><HubIcon name="profile" /> 求职资料</button>
        <button class="btn primary" @click="showAdd = !showAdd"><HubIcon name="plus" /> 添加信息源</button>
      </div>
    </div>

    <div v-if="showSchedule" class="card jobs-form">
      <div class="side-head">
        <strong>职位推荐定时更新</strong>
        <button class="btn ghost sm" @click="showSchedule = false">收起</button>
      </div>
      <p class="muted tiny" style="margin:6px 0 10px">
        服务运行期间自动按频率拉取所有已启用的信息源并完成去重，结果按表内更新时间倒序展示。
      </p>
      <div class="row" style="flex-wrap:wrap;gap:14px;align-items:center">
        <label style="display:flex;align-items:center;gap:6px;font-weight:600">
          <input v-model="jobsSched.enabled" type="checkbox" /> 启用定时更新
        </label>
        <label style="display:flex;align-items:center;gap:6px">
          <span class="muted tiny">更新频率</span>
          <select v-model.number="jobsSched.interval_minutes">
            <option :value="30">每 30 分钟</option>
            <option :value="60">每 1 小时</option>
            <option :value="180">每 3 小时</option>
            <option :value="360">每 6 小时</option>
            <option :value="720">每 12 小时</option>
            <option :value="1440">每 24 小时</option>
          </select>
        </label>
        <label class="muted tiny" style="display:flex;align-items:center;gap:5px">
          <input v-model="jobsSched.sync_docs" type="checkbox" /> 同时同步腾讯文档源（需 Playwright）
        </label>
      </div>
      <div class="row" style="justify-content:space-between;align-items:center;margin-top:12px;flex-wrap:wrap;gap:8px">
        <div class="muted tiny">
          <span>上次更新：{{ fmtTime(jobsSched.last_run_at) }}</span>
          <span v-if="jobsSched.last_summary"> · {{ jobsSched.last_summary }}</span>
          <span v-if="jobsSched.enabled && jobsSched.next_run_at"> · 下次预计：{{ fmtTime(jobsSched.next_run_at) }}</span>
        </div>
        <div class="row">
          <button class="btn ghost sm" :disabled="schedRunning || jobsSched.running" @click="runScheduleNow">
            {{ schedRunning || jobsSched.running ? '更新中…' : '立即执行一次' }}
          </button>
          <button class="btn primary sm" :disabled="schedSaving" @click="saveSchedule">
            {{ schedSaving ? '保存中…' : '保存定时设置' }}
          </button>
        </div>
      </div>
    </div>

    <div class="card jobs-docs-bar">
      <strong class="tiny">腾讯文档同步</strong>
      <input v-model="docsUrl" type="text" placeholder="https://docs.qq.com/smartsheet/..." />
      <button class="btn sm" :disabled="busy" @click="syncDocs"><HubIcon name="download" /> 同步并去重</button>
      <span class="muted tiny">无需登录或导出，自动读取公开表格并去重</span>
    </div>

    <div class="stat-grid">
      <div class="stat-box"><span class="label">已收录职位</span><span class="num">{{ recs.stats.total_collected }}</span></div>
      <div class="stat-box"><span class="label">待推荐</span><span class="num">{{ recs.total }}</span></div>
      <div class="stat-box"><span class="label">已投递去重</span><span class="num">{{ recs.stats.dedup_applied }}</span></div>
      <div class="stat-box"><span class="label">已屏蔽公司</span><span class="num">{{ recs.stats.blocked_companies }}</span></div>
    </div>

    <div v-if="showAdd" class="card jobs-form">
      <div class="side-head"><strong>添加信息源</strong><button class="btn ghost sm" @click="showAdd = false">收起</button></div>
      <div class="form-grid">
        <label>
          <span>来源名称</span>
          <input v-model="sourceForm.name" type="text" placeholder="如：内推汇总表" />
        </label>
        <label>
          <span>解析格式</span>
          <select v-model="sourceForm.kind">
            <option value="auto">自动识别</option>
            <option value="json">JSON</option>
            <option value="csv">CSV / TSV</option>
            <option value="xlsx">Excel (.xlsx)</option>
            <option value="docs_qq">腾讯文档（浏览器自动同步）</option>
            <option value="markdown">Markdown 表格</option>
            <option value="html">HTML 表格</option>
          </select>
        </label>
        <label class="wide">
          <span>地址（http(s) 链接或本地文件路径）</span>
          <input v-model="sourceForm.url" type="text" placeholder="https://example.com/jobs.json 或 data/jobs/export.xlsx" />
        </label>
      </div>
      <div class="row" style="margin-top: 10px">
        <button class="btn primary sm" :disabled="busy" @click="addSource">添加并拉取</button>
        <span class="muted tiny">支持 JSON / CSV / Markdown / HTML 表格；动态渲染的在线表格分享页需先导出为静态文件再填本地路径。</span>
      </div>
    </div>

    <div class="card jobs-section">
      <div class="side-head">
        <strong>信息源（{{ sources.length }}）</strong>
        <span class="muted tiny">字段自动识别：公司 / 岗位 / 链接 / 内推码 / 地点 / 行业 / 类型 / 备注</span>
      </div>
      <div v-if="!sources.length" class="muted tiny pad">
        还没有信息源。点右上角「添加信息源」，填一个返回 JSON/CSV 的链接或本地导出的表格文件。
      </div>
      <div v-else class="source-list">
        <div v-for="s in sources" :key="s.id" class="source-item">
          <div class="source-main">
            <div class="row">
              <strong>{{ s.name }}</strong>
              <span class="tag" :class="s.enabled ? 'tag-ok' : 'tag-muted'">{{ s.enabled ? '启用' : '停用' }}</span>
              <span v-if="s.last_status" class="tag" :class="s.last_status === 'ok' ? 'tag-ok' : 'tag-bad'">
                {{ s.last_status === 'ok' ? '正常' : '拉取失败' }}
              </span>
            </div>
            <div class="muted tiny source-url" :title="s.url">{{ sourceUrlLabel(s.url) }}</div>
            <div v-if="s.last_error" class="tiny tag-bad">{{ s.last_error }}</div>
            <div class="muted tiny">上次拉取：{{ fmtTime(s.last_fetched_at) }}</div>
          </div>
          <div class="row">
            <button class="btn ghost sm" :disabled="busy" @click="fetchSource(s.id)">拉取</button>
            <button class="btn ghost sm" @click="toggleSource(s)">{{ s.enabled ? '停用' : '启用' }}</button>
            <button class="btn ghost sm" @click="removeSource(s)">删除</button>
          </div>
        </div>
      </div>
    </div>

    <div class="jobs-section">
      <div class="side-head">
        <strong>推荐职位（{{ recs.total }}）</strong>
        <div class="row" style="flex-wrap:wrap;gap:6px">
          <input v-model="query" type="text" class="jobs-search" placeholder="空格分隔多关键词（如：苏州 后端）"
                 @keyup.enter="search" />
          <button class="btn ghost sm" @click="search">搜索</button>
        </div>
      </div>
      <div class="card" style="padding:10px 12px;margin-bottom:10px;display:flex;flex-direction:column;gap:8px">
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
          <select class="select" style="width:auto;font-size:12px" @change="addMultiFromSelect(filterLocations, $event)">
            <option value="">+ 添加城市{{ filterLocations.length ? ` (${filterLocations.length})` : '' }}</option>
            <option v-for="loc in recs.facets?.locations || []" :key="loc" :value="loc">{{ filterLocations.includes(loc) ? '✓ ' : '' }}{{ loc }}</option>
          </select>
          <select class="select" style="width:auto;font-size:12px" @change="addMultiFromSelect(filterIndustries, $event)">
            <option value="">+ 添加行业{{ filterIndustries.length ? ` (${filterIndustries.length})` : '' }}</option>
            <option v-for="ind in recs.facets?.industries || []" :key="ind" :value="ind">{{ filterIndustries.includes(ind) ? '✓ ' : '' }}{{ ind }}</option>
          </select>
          <select class="select" style="width:auto;font-size:12px" @change="addMultiFromSelect(filterJobTypes, $event)">
            <option value="">+ 添加类型{{ filterJobTypes.length ? ` (${filterJobTypes.length})` : '' }}</option>
            <option v-for="jt in recs.facets?.job_types || []" :key="jt" :value="jt">{{ filterJobTypes.includes(jt) ? '✓ ' : '' }}{{ jt }}</option>
          </select>
          <select v-if="(recs.facets?.sources?.length || 0) > 1" class="select" style="width:auto;font-size:12px" @change="addMultiFromSelect(filterSourceIds, $event)">
            <option value="">+ 添加信息源{{ filterSourceIds.length ? ` (${filterSourceIds.length})` : '' }}</option>
            <option v-for="src in recs.facets?.sources || []" :key="src.id" :value="src.id">{{ filterSourceIds.includes(src.id) ? '✓ ' : '' }}{{ src.name }} ({{ src.count }})</option>
          </select>
          <label class="muted tiny" style="display:inline-flex;align-items:center;gap:4px;cursor:pointer">
            <input v-model="onlyReferral" type="checkbox" @change="loadAll" /> 仅看带内推码
          </label>
          <label class="muted tiny" style="display:inline-flex;align-items:center;gap:4px;cursor:pointer">
            <input v-model="onlyHasUrl" type="checkbox" @change="loadAll" /> 仅看有链接
          </label>
          <button
            class="btn sm"
            :class="sortBy === 'match' ? 'primary' : 'ghost'"
            @click="sortBy = sortBy === 'match' ? 'latest' : 'match'; loadAll()"
          >
            {{ sortBy === 'match' ? '按匹配度优先 ↓' : '按更新时间' }}
          </button>
          <button v-if="hasJobFilter" class="btn ghost sm" @click="clearJobFilters">清空筛选</button>
        </div>
        <div v-if="filterLocations.length || filterIndustries.length || filterJobTypes.length || filterSourceIds.length" style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
          <span v-for="loc in filterLocations" :key="'loc-'+loc" class="tag tag-ok" style="cursor:pointer" @click="toggleMulti(filterLocations, loc)">城市：{{ loc }} ×</span>
          <span v-for="ind in filterIndustries" :key="'ind-'+ind" class="tag tag-ok" style="cursor:pointer" @click="toggleMulti(filterIndustries, ind)">行业：{{ ind }} ×</span>
          <span v-for="jt in filterJobTypes" :key="'jt-'+jt" class="tag tag-ok" style="cursor:pointer" @click="toggleMulti(filterJobTypes, jt)">类型：{{ jt }} ×</span>
          <span v-for="sid in filterSourceIds" :key="'src-'+sid" class="tag tag-ok" style="cursor:pointer" @click="toggleMulti(filterSourceIds, sid)">来源：{{ recs.facets?.sources.find(s => s.id === sid)?.name || sid }} ×</span>
        </div>
      </div>
      <div v-if="!recs.items.length" class="card muted tiny pad">
        {{ hasJobFilter ? '没有符合当前筛选条件的职位，试试放宽筛选或清空条件。' : '暂无待推荐职位：先添加并拉取信息源；已投递或已屏蔽的公司不会显示在这里。' }}
      </div>
      <div v-else class="job-list">
        <div v-for="job in recs.items" :key="job.id" class="card job-card">
          <div class="job-head">
            <div>
              <strong class="job-company">{{ job.company }}</strong>
              <span class="job-position">{{ job.position }}</span>
            </div>
            <div class="row">
              <button class="btn primary sm" @click="openAssist(job)">去投递</button>
              <button class="btn ghost sm" @click="block(job)">不感兴趣</button>
            </div>
          </div>
          <div class="row job-tags">
            <span v-if="job.match_reasons?.length" class="tag tag-ok">★ 匹配：{{ job.match_reasons.join(' · ') }}</span>
            <span v-if="job.location" class="tag">{{ job.location }}</span>
            <span v-if="job.industry" class="tag">{{ job.industry }}</span>
            <span v-if="job.job_type" class="tag">{{ job.job_type }}</span>
            <span v-if="job.referral_code" class="tag tag-ok">内推码：{{ job.referral_code }}</span>
            <span class="muted tiny">{{ job.source_name }} · 更新于 {{ fmtTime(job.source_updated_at || job.discovered_at) }}</span>
          </div>
          <p v-if="job.note" class="muted tiny job-note">{{ job.note }}</p>
        </div>
      </div>
    </div>

    <div class="card jobs-section">
      <div class="side-head"><strong>已屏蔽公司（{{ blocked.length }}）</strong></div>
      <div v-if="!blocked.length" class="muted tiny pad">没有屏蔽任何公司。</div>
      <div v-else class="row blocked-list">
        <span v-for="b in blocked" :key="b.company_norm" class="tag tag-muted">
          {{ b.company }}
          <button class="link-btn" @click="unblock(b.company_norm)">恢复</button>
        </span>
      </div>
    </div>

    <div v-if="assist" class="modal-mask" @click.self="assist = null">
      <div class="card modal-card">
        <div class="side-head">
          <strong>投递助手 · {{ assist.job.company }}</strong>
          <button class="btn ghost sm" @click="assist = null">关闭</button>
        </div>
        <p class="muted tiny">{{ assist.job.company }} · {{ assist.job.position }}</p>
        <ol class="tiny checklist">
          <li v-for="(step, i) in assist.checklist" :key="i">{{ step }}</li>
        </ol>
        <div class="assist-box">
          <div class="tiny muted">备用信息（内推码 / 简历版本 / 应聘岗位）</div>
          <pre>{{ assist.clipboard }}</pre>
          <button class="btn ghost sm" @click="copyText(assist.clipboard)">复制备用信息</button>
        </div>

        <div class="row" style="margin: 12px 0">
          <button class="btn primary sm" @click="openUrl(assist.url)">
            <HubIcon name="arrow" /> 去投递
          </button>
        </div>
        <p class="muted tiny" style="margin-top: -4px">
          打开招聘页后，点浏览器右上角「Career Hub 网申助手」扩展即可快速填充、补充空项或一键登记投递。
        </p>

        <div class="form-grid" style="margin-top: 12px">
          <label>
            <span>投递渠道</span>
            <select v-model="registerForm.channel">
              <option>官网</option><option>内推</option><option>BOSS直聘</option><option>牛客</option><option>实习僧</option><option>其他</option>
            </select>
          </label>
          <label>
            <span>投递日期</span>
            <input v-model="registerForm.applied_at" type="date" />
          </label>
          <label class="wide">
            <span>备注（可选）</span>
            <input v-model="registerForm.note" type="text" placeholder="如：内推码已填 / 岗位 JD 备注" />
          </label>
        </div>
        <div class="row" style="margin-top: 12px">
          <button class="btn primary sm" :disabled="busy" @click="register">已投递，登记并去重</button>
          <button class="btn ghost sm" @click="assist = null">稍后再说</button>
        </div>
      </div>
    </div>

    <div v-if="showProfile" class="modal-mask" @click.self="showProfile = false">
      <div class="card modal-card modal-wide">
        <div class="side-head">
          <strong>填表资料</strong>
          <button class="btn ghost sm" @click="showProfile = false">关闭</button>
        </div>
        <p class="muted tiny" style="margin-top: 0">
          用于一键填表，只保存在本机 data/autofill_profile.json，不会上传到任何服务器。留空的字段不会被填写。
        </p>
        <div v-for="g in groupedFields" :key="g.name" class="autofill-group">
          <div class="autofill-group-title tiny muted">{{ g.name }}</div>
          <div class="form-grid">
            <label v-for="f in g.fields" :key="f.key">
              <span>{{ f.label }}</span>
              <input v-model="profileForm[f.key]" type="text" :placeholder="f.placeholder" />
            </label>
          </div>
        </div>
        <div class="form-grid" style="margin-top: 12px">
          <label>
            <span>简历附件（自动上传到「简历 / 附件」字段）</span>
            <select v-model="profileForm.resume_id">
              <option value="">自动（最新一份简历）</option>
              <option v-for="r in resumes" :key="r.id" :value="r.id">
                {{ r.title }}（v{{ r.current_version }}）
              </option>
            </select>
          </label>
          <label class="wide">
            <span>其他字段（每行「字段名=值」，可匹配网站上的任意自定义问题，值支持 {company} / {position} 占位符）</span>
            <textarea v-model="customText" rows="3" placeholder="期望薪资=面议&#10;是否接受调剂=是"></textarea>
          </label>
        </div>
        <div class="row" style="margin-top: 12px">
          <button class="btn primary sm" :disabled="savingProfile" @click="saveProfile">
            {{ savingProfile ? '保存中…' : '保存填表资料' }}
          </button>
          <span class="muted tiny">一键填表只填写不提交；验证码、协议勾选、复杂日期/级联控件需手动完成。</span>
        </div>
      </div>
    </div>
  </div>
</template>
