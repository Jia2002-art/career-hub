<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'
import type { BlockedCompany, JobApplyAssist, JobItem, JobRecommendations, JobSource } from '../types'
import HubIcon from './HubIcon.vue'

const emit = defineEmits<{ toast: [msg: string, err?: boolean] }>()

const sources = ref<JobSource[]>([])
const recs = ref<JobRecommendations>({
  items: [], total: 0,
  stats: { total_collected: 0, blocked_companies: 0, dedup_applied: 0, dedup_blocked: 0 },
})
const blocked = ref<BlockedCompany[]>([])
const query = ref('')
const busy = ref(false)
const showAdd = ref(false)
const sourceForm = ref({ name: '', url: '', kind: 'auto' })
const docsUrl = ref('https://docs.qq.com/smartsheet/DZkdPVGtGb1ZvaG5R?tab=t00i2h')
const assist = ref<JobApplyAssist | null>(null)
const registerForm = ref({ channel: '官网', applied_at: '', note: '' })
const openingBrowser = ref(false)

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

function fmtTime(s: string | null | undefined): string {
  if (!s) return '—'
  return s.replace('T', ' ').slice(0, 16)
}

async function loadAll() {
  try {
    const [s, r, b] = await Promise.all([
      api.jobSources(), api.jobRecommendations(query.value), api.blockedCompanies(),
    ])
    sources.value = s.items
    recs.value = r
    blocked.value = b.items
  } catch (e) {
    emit('toast', String(e), true)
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
    emit('toast', `已在内置浏览器打开：${res.title || res.url}`)
  } catch (e) {
    emit('toast', `${String(e)}，已改用系统浏览器打开`, true)
    if (assist.value.url) window.open(assist.value.url, '_blank', 'noopener')
  } finally {
    openingBrowser.value = false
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

onMounted(loadAll)
</script>

<template>
  <div class="jobs-page">
    <div class="page-head">
      <div>
        <h2>职位推荐</h2>
        <p class="muted">自定义信息源拉取，按已投递记录与公司屏蔽自动去重，按表内更新时间倒序展示。</p>
      </div>
      <div class="row">
        <button class="btn ghost" :disabled="busy" @click="fetchAll"><HubIcon name="download" /> 拉取全部</button>
        <button class="btn primary" @click="showAdd = !showAdd"><HubIcon name="plus" /> 添加信息源</button>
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
            <div class="muted tiny source-url" :title="s.url">{{ s.url }}</div>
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
        <div class="row">
          <input v-model="query" type="text" class="jobs-search" placeholder="搜索公司 / 岗位 / 地点"
                 @keyup.enter="search" />
          <button class="btn ghost sm" @click="search">搜索</button>
        </div>
      </div>
      <div v-if="!recs.items.length" class="card muted tiny pad">
        暂无待推荐职位：先添加并拉取信息源；已投递或已屏蔽的公司不会显示在这里。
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
          <strong>半自动投递助手 · {{ assist.job.company }}</strong>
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
          <button class="btn primary sm" :disabled="openingBrowser" @click="openInBrowser">
            <HubIcon name="arrow" /> {{ openingBrowser ? '正在打开…' : '在内置浏览器打开' }}
          </button>
          <button class="btn ghost sm" @click="openUrl(assist.url)">用系统浏览器</button>
          <span class="muted tiny">内置窗口由应用托管，登录态单独保存，后续可自动填表</span>
        </div>
        <div class="form-grid">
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
  </div>
</template>
