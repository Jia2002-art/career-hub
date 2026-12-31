<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import HubIcon from './HubIcon.vue'
import type { Post, PostMatch, PostsSchedule, Stats, UserProfile } from '../types'

const props = defineProps<{ stats: Stats; presetPostFingerprint?: string | null }>()
const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'toast', msg: string, err?: boolean): void
  (e: 'goProfile'): void
  (e: 'consumedPreset'): void
}>()

const items = ref<Post[]>([])
const total = ref(0)
const loading = ref(true)
const loadError = ref(false)
let lastRequest = 0
const POSTS_FILTER_KEY = 'career_hub_posts_filters_v1'
function loadSavedPostFilters(): Record<string, any> {
  try {
    return JSON.parse(localStorage.getItem(POSTS_FILTER_KEY) || '{}') || {}
  } catch {
    return {}
  }
}
const _savedPost = loadSavedPostFilters()
const q = ref<string>(typeof _savedPost.q === 'string' ? _savedPost.q : '')
const contentTypes = ref<string[]>(Array.isArray(_savedPost.contentTypes) ? _savedPost.contentTypes : [])
const seasons = ref<string[]>(Array.isArray(_savedPost.seasons) ? _savedPost.seasons : [])
const techs = ref<string[]>(Array.isArray(_savedPost.techs) ? _savedPost.techs : [])
const companies = ref<string[]>(Array.isArray(_savedPost.companies) ? _savedPost.companies : [])
const onlyFav = ref<boolean>(Boolean(_savedPost.onlyFav))
function toggleTag(list: string[], val: string) {
  const idx = list.indexOf(val)
  if (idx >= 0) list.splice(idx, 1)
  else list.push(val)
  load()
}
function addTagFromSelect(list: string[], event: Event) {
  const sel = event.target as HTMLSelectElement
  const val = sel.value
  if (val && !list.includes(val)) {
    list.push(val)
    load()
  }
  sel.value = ''
}
const profile = ref<UserProfile | null>(null)
const onlyMatched = ref<boolean>(Boolean(_savedPost.onlyMatched))
const minMatch = ref<'' | 'mid' | 'strong'>(_savedPost.minMatch === 'mid' || _savedPost.minMatch === 'strong' ? _savedPost.minMatch : '')
const sortBy = ref<'latest' | 'match'>(_savedPost.sortBy === 'match' ? 'match' : 'latest')
watch(
  [q, contentTypes, seasons, techs, companies, onlyFav, onlyMatched, minMatch, sortBy],
  () => {
    try {
      localStorage.setItem(POSTS_FILTER_KEY, JSON.stringify({
        q: q.value,
        contentTypes: contentTypes.value,
        seasons: seasons.value,
        techs: techs.value,
        companies: companies.value,
        onlyFav: onlyFav.value,
        onlyMatched: onlyMatched.value,
        minMatch: minMatch.value,
        sortBy: sortBy.value,
      }))
    } catch { /* ignore */ }
  },
  { deep: true },
)
const favSet = ref<Set<string>>(new Set())
const detail = ref<Post | null>(null)
// 站内大图查看：当前索引（null 表示未打开），图片列表跟随详情
const viewerIndex = ref<number | null>(null)
const viewerImages = computed<string[]>(() => detail.value?.images || [])
const imgEl = ref<HTMLImageElement | null>(null)
const zoom = ref(1)
const pan = ref({ x: 0, y: 0 })
const drag = ref<{ active: boolean; sx: number; sy: number; ox: number; oy: number; moved: number; id: number } | null>(null)
const showCollect = ref(false)
const showSchedule = ref(false)
const importPath = ref('')
const busy = ref(false)
const schedSaving = ref(false)
const schedRunning = ref(false)
const postsSched = ref<PostsSchedule>({
  enabled: false,
  interval_minutes: 360,
  queries: ['后端 面经'],
  max_details: 6,
  max_requests: 12,
  delay: 2.0,
  no_tag: false,
  last_run_at: '',
  last_status: '',
  last_summary: '',
  next_run_at: '',
  running: false,
})
const schedQueriesText = ref('后端 面经')

function fmtSchedTime(s: string): string {
  return s ? s.replace('T', ' ').slice(0, 16) : '—'
}

function fmtInterval(min: number): string {
  if (min >= 1440 && min % 1440 === 0) return `每 ${min / 1440} 天`
  if (min >= 60 && min % 60 === 0) return `每 ${min / 60} 小时`
  return `每 ${min} 分钟`
}

async function loadSchedule() {
  try {
    const all = await api.getSchedules()
    postsSched.value = all.posts
    schedQueriesText.value = (all.posts.queries || []).join('，')
  } catch {
    // 定时配置读取失败不影响帖子浏览
  }
}

async function saveSchedule() {
  schedSaving.value = true
  try {
    const queries = schedQueriesText.value
      .split(/[,，\n]/)
      .map(s => s.trim())
      .filter(Boolean)
    const updated = await api.updatePostsSchedule({
      enabled: postsSched.value.enabled,
      interval_minutes: postsSched.value.interval_minutes,
      queries: queries.length ? queries : ['后端 面经'],
      max_details: postsSched.value.max_details,
      max_requests: postsSched.value.max_requests,
      delay: postsSched.value.delay,
      no_tag: postsSched.value.no_tag,
    })
    postsSched.value = updated
    schedQueriesText.value = (updated.queries || []).join('，')
    emit('toast', updated.enabled
      ? `已开启帖子库定时更新（${fmtInterval(updated.interval_minutes)}）`
      : '已关闭帖子库定时更新')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    schedSaving.value = false
  }
}

async function runScheduleNow() {
  schedRunning.value = true
  try {
    const updated = await api.runScheduleNow('posts') as PostsSchedule
    postsSched.value = updated
    emit('toast', `定时任务已执行：${updated.last_summary}`, updated.last_status === 'error')
    await load()
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    schedRunning.value = false
  }
}

const collectForm = ref({
  query: '后端 面经',
  pages: 1,
  max_details: 6,
  max_requests: 12,
  delay: 2.0,
  no_tag: false,
})

function coverStyle(p: Post): string {
  let h = 0
  for (let i = 0; i < p.title.length; i++) h = (h * 31 + p.title.charCodeAt(i)) >>> 0
  return `tone-${h % 6}`
}

// ---- 用户画像：只做标记与高亮，不改排序 ----
const PROFILE_KEYS = ['target_roles', 'tech_stack', 'companies', 'seasons', 'content_types', 'keywords'] as const
const profileActive = computed(() => {
  const p = profile.value
  return !!p && PROFILE_KEYS.some(k => (p[k]?.length || 0) > 0)
})
const profileText = computed(() => {
  const p = profile.value
  if (!p) return ''
  const parts: string[] = []
  if (p.target_roles?.length) parts.push(`岗位 ${p.target_roles.join(' / ')}`)
  if (p.tech_stack?.length) parts.push(`技术栈 ${p.tech_stack.join(' / ')}`)
  if (p.companies?.length) parts.push(`公司 ${p.companies.join(' / ')}`)
  if (p.seasons?.length) parts.push(`招聘季 ${p.seasons.join(' / ')}`)
  if (p.content_types?.length) parts.push(`类型 ${p.content_types.join(' / ')}`)
  if (p.keywords?.length) parts.push(`关键词 ${p.keywords.join(' / ')}`)
  return parts.join(' · ')
})
function isHit(p: Post, label: string): boolean {
  return !!p.match?.matched && (p.match.hits || []).some(h => h.label === label)
}
function matchLv(m?: PostMatch | null): string {
  const p = m?.percent || 0
  return p >= 66 ? 'lv-strong' : p >= 33 ? 'lv-mid' : 'lv-low'
}
function matchBrief(m?: PostMatch | null): string {
  if (!m?.hits?.length) return ''
  return m.hits.slice(0, 3).map(h => h.label).join(' · ')
}
function matchTitle(m?: PostMatch | null): string {
  if (!m?.hits?.length) return ''
  return m.hits.map(h => `${h.kind_label}：${h.label}`).join('；')
}
async function loadProfile() {
  try {
    const r = await api.getProfile()
    profile.value = r.profile
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function seasonGroup(p: Post): string {
  const text = (p.seasons || []).join(' ')
  if (text.includes('春招')) return '春招'
  if (['秋招', '提前批', '校招'].some(k => text.includes(k))) return '秋招'
  if (['暑期实习', '日常实习', '实习', '转正'].some(k => text.includes(k))) return '实习'
  return '未标注'
}

const SEASON_CLASS: Record<string, string> = {
  实习: 's-shixi',
  秋招: 's-qiuzhao',
  春招: 's-chunzhao',
  未标注: 's-none',
}
const TYPE_CLASS: Record<string, string> = {
  面经: 't-exam',
  简历: 't-resume',
  实习经历: 't-intern',
  项目经历: 't-project',
  秋招流程: 't-flow',
  其他: 't-other',
}
function seasonClass(g: string): string { return SEASON_CLASS[g] || 's-none' }
function typeClass(t: string): string { return TYPE_CLASS[t] || 't-other' }

function coverTag(p: Post): string {
  return p.companies[0] || p.job_tracks[0] || '校招 / 实习'
}

function cardTags(p: Post): string[] {
  return [...p.tech_stack.slice(0, 3), ...p.job_tracks.slice(0, 1)].slice(0, 3)
}

function avatarChar(name: string): string {
  return (name || '匿').trim().slice(0, 1)
}

function hasFilter(): boolean {
  return Boolean(q.value.trim() || contentTypes.value.length || seasons.value.length || techs.value.length || companies.value.length || onlyFav.value || onlyMatched.value || minMatch.value)
}

function clearFilters() {
  q.value = ''
  contentTypes.value = []
  seasons.value = []
  techs.value = []
  companies.value = []
  onlyFav.value = false
  onlyMatched.value = false
  minMatch.value = ''
  sortBy.value = 'latest'
  load()
}

async function loadFavorites() {
  try {
    const r = await api.favorites()
    favSet.value = new Set(r.fingerprints)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function toggleFav(fp: string) {
  try {
    const on = favSet.value.has(fp)
    if (on) await api.removeFavorite(fp)
    else await api.addFavorite(fp)
    const next = new Set(favSet.value)
    if (on) next.delete(fp)
    else next.add(fp)
    favSet.value = next
    if (onlyFav.value) await load()
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function load() {
  const request = ++lastRequest
  loadError.value = false
  loading.value = true
  try {
    const res = await api.posts({
      q: q.value.trim(),
      content_type: contentTypes.value.join(','),
      season: seasons.value.join(','),
      tech: techs.value.join(','),
      company: companies.value.join(','),
      favorites_only: onlyFav.value,
      matched_only: onlyMatched.value,
      min_match: minMatch.value,
      sort: sortBy.value,
      limit: 100,
    })
    if (request !== lastRequest) return
    items.value = res.items
    total.value = res.total
  } catch (e) {
    if (request !== lastRequest) return
    loadError.value = true
    emit('toast', String(e), true)
  } finally {
    if (request === lastRequest) loading.value = false
  }
}

async function openDetail(fp: string) {
  viewerIndex.value = null
  try {
    detail.value = await api.postDetail(fp)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

// 正文（Markdown 渲染后）里的图片点击 → 打开对应大图；站外链接走新窗口
function onArticleClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (!target || target.tagName !== 'IMG') return
  const img = target as HTMLImageElement
  const src = (img.getAttribute('src') || '').split('#')[0]
  const list = detail.value?.images || []
  const i = list.findIndex(u => u.split('#')[0] === src)
  if (i >= 0) openViewer(i)
}

function preloadNeighbors() {
  const n = viewerImages.value.length
  const i = viewerIndex.value
  if (i === null || n < 2) return
  for (const k of [(i + 1) % n, (i - 1 + n) % n]) {
    const img = new Image()
    img.src = viewerImages.value[k]
  }
}

function prepViewer() {
  zoom.value = 1
  pan.value = { x: 0, y: 0 }
  drag.value = null
}

function openViewer(i: number) {
  viewerIndex.value = i
  prepViewer()
  preloadNeighbors()
}

function closeViewer() {
  viewerIndex.value = null
  prepViewer()
}

function stepViewer(delta: number) {
  const n = viewerImages.value.length
  const i = viewerIndex.value
  if (!n || i === null) return
  viewerIndex.value = (i + delta + n) % n
  prepViewer()
  preloadNeighbors()
}

function clampPan() {
  const el = imgEl.value
  if (!el) return
  const maxX = Math.max(0, (el.clientWidth * (zoom.value - 1)) / 2)
  const maxY = Math.max(0, (el.clientHeight * (zoom.value - 1)) / 2)
  pan.value = {
    x: Math.min(maxX, Math.max(-maxX, pan.value.x)),
    y: Math.min(maxY, Math.max(-maxY, pan.value.y)),
  }
}

function applyZoom(z: number) {
  const next = Math.min(4, Math.max(1, z))
  zoom.value = next
  if (next === 1) pan.value = { x: 0, y: 0 }
  else clampPan()
}

function zoomIn() { applyZoom(zoom.value + 0.5) }
function zoomOut() { applyZoom(zoom.value - 0.5) }
function toggleZoom() { applyZoom(zoom.value > 1.01 ? 1 : 2) }

function onWheel(e: WheelEvent) {
  applyZoom(zoom.value * (e.deltaY < 0 ? 1.2 : 1 / 1.2))
}

function onImgDown(e: PointerEvent) {
  const el = imgEl.value
  if (!el) return
  drag.value = { active: zoom.value > 1, sx: e.clientX, sy: e.clientY, ox: pan.value.x, oy: pan.value.y, moved: 0, id: e.pointerId }
  try { el.setPointerCapture(e.pointerId) } catch { /* ignore */ }
}

function onImgMove(e: PointerEvent) {
  const d = drag.value
  if (!d || d.id !== e.pointerId) return
  const dx = e.clientX - d.sx
  const dy = e.clientY - d.sy
  d.moved = Math.max(d.moved, Math.hypot(dx, dy))
  if (d.active) {
    pan.value = { x: d.ox + dx, y: d.oy + dy }
    clampPan()
  }
}

function onImgUp(e: PointerEvent) {
  const d = drag.value
  if (!d || d.id !== e.pointerId) return
  try { imgEl.value?.releasePointerCapture(e.pointerId) } catch { /* ignore */ }
  if (d.moved < 5) toggleZoom()
  drag.value = null
}

function onKeydown(e: KeyboardEvent) {
  if (viewerIndex.value === null) {
    if (e.key === 'Escape' && detail.value) detail.value = null
    return
  }
  if (e.key === 'Escape') {
    e.preventDefault()
    if (zoom.value > 1) applyZoom(1)
    else closeViewer()
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    stepViewer(-1)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    stepViewer(1)
  } else if (e.key === '+' || e.key === '=') {
    e.preventDefault()
    zoomIn()
  } else if (e.key === '-') {
    e.preventDefault()
    zoomOut()
  } else if (e.key === '0') {
    e.preventDefault()
    applyZoom(1)
  }
}

async function runCollect() {
  busy.value = true
  try {
    const r = await api.nowcoder(collectForm.value)
    emit('toast', `采集完成：候选 ${r.candidates} / 入库 ${r.inserted} / 请求 ${r.requests} 次${r.stopped_reason ? '（已停止：' + r.stopped_reason + '）' : ''}`)
    showCollect.value = false
    await load()
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

async function runRefreshImages() {
  busy.value = true
  try {
    const r = await api.refreshImages()
    emit('toast', `补图完成：待补 ${r.targets} 篇 / 已补 ${r.updated} 篇 / 链接 ${r.images} 条 / 请求 ${r.requests} 次${r.stopped_reason ? '（已停止：' + r.stopped_reason + '）' : ''}`)
    await load()
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

const ocrBusy = ref(false)
async function runOcr() {
  if (!detail.value) return
  const fp = detail.value.fingerprint
  ocrBusy.value = true
  try {
    const r = await api.runOcr(fp)
    if (detail.value?.fingerprint === fp) detail.value = { ...detail.value, ocr: r.ocr }
    const res = r.result as { images?: number; failed?: number; error?: string }
    const msg = res.error
      ? `看图摘录未完成：${res.error}`
      : `看图摘录完成：${res.images ?? 0} 张图${res.failed ? '，失败 ' + res.failed : ''}`
    emit('toast', msg, Boolean(res.error))
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    ocrBusy.value = false
  }
}

async function runImport() {
  const paths = importPath.value.split(/[,，\n]/).map(s => s.trim()).filter(Boolean)
  if (!paths.length) return
  busy.value = true
  try {
    const r = await api.importPaths(paths)
    emit('toast', `导入完成：读入 ${r.read} / 去重 ${r.duplicates} / 入库 ${r.inserted} / 片段 ${r.snippets}`)
    importPath.value = ''
    await load()
    emit('refresh')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

watch(() => props.presetPostFingerprint, (fp) => {
  if (fp) {
    void openDetail(fp)
    emit('consumedPreset')
  }
})

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  await loadProfile()
  await loadFavorites()
  await load()
  loadSchedule()
  if (props.presetPostFingerprint) {
    void openDetail(props.presetPostFingerprint)
    emit('consumedPreset')
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div>
    <header class="discover-head">
      <div class="skyline" aria-hidden="true">
        <span class="flight-trail"></span>
        <span class="paper-plane"></span>
      </div>
      <div class="library-title">
        <h2>帖子库</h2>
        <span>{{ stats.posts }} 篇帖子</span>
        <span>{{ Object.keys(stats.companies).length }} 家公司</span>
      </div>
      <div class="discover-tools">
        <form class="search-pill" role="search" @submit.prevent="load">
          <HubIcon name="search" />
          <input v-model="q" type="search" aria-label="搜索帖子" placeholder="搜索面经、公司、技术栈…" />
          <button class="btn primary" :disabled="loading">搜索</button>
        </form>
        <button class="btn" :class="{ primary: postsSched.enabled && !showSchedule }"
                :aria-expanded="showSchedule" @click="showSchedule = !showSchedule; if (showSchedule) showCollect = false">
          {{ postsSched.enabled ? `定时：${fmtInterval(postsSched.interval_minutes)}` : '定时更新' }}
        </button>
        <button class="btn import-toggle" :aria-expanded="showCollect"
                @click="showCollect = !showCollect; if (showCollect) showSchedule = false">
          <HubIcon :name="showCollect ? 'close' : 'plus'" />{{ showCollect ? '收起' : '采集 / 导入' }}
        </button>
      </div>
    </header>

    <div v-if="showSchedule" class="card" style="margin-bottom:16px">
      <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:8px">
        <h3 class="card-title" style="margin:0">帖子库定时自动采集</h3>
        <button class="btn ghost sm" @click="showSchedule = false">收起</button>
      </div>
      <p class="muted" style="margin-top:0">
        服务运行期间（如托盘常驻）自动按频率增量采集牛客公开面经，沿用保守限流参数，命中限流立即停止。
      </p>
      <div class="row" style="margin-bottom:12px;align-items:flex-end;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;padding-bottom:9px;font-weight:600">
          <input v-model="postsSched.enabled" type="checkbox" /> 启用定时更新
        </label>
        <div class="field" style="flex:0 0 140px">
          <label>更新频率</label>
          <select v-model.number="postsSched.interval_minutes" class="select">
            <option :value="60">每 1 小时</option>
            <option :value="180">每 3 小时</option>
            <option :value="360">每 6 小时</option>
            <option :value="720">每 12 小时</option>
            <option :value="1440">每 24 小时</option>
          </select>
        </div>
        <div class="field" style="flex:2;min-width:200px">
          <label>采集关键词（逗号分隔，最多 3 个）</label>
          <input v-model="schedQueriesText" class="input" placeholder="后端 面经，AI应用 面经" />
        </div>
        <div class="field" style="flex:0 0 84px">
          <label>详情篇数</label>
          <input v-model.number="postsSched.max_details" type="number" min="1" max="10" class="input" />
        </div>
        <div class="field" style="flex:0 0 92px">
          <label>请求上限</label>
          <input v-model.number="postsSched.max_requests" type="number" min="1" max="16" class="input" />
        </div>
        <label class="muted" style="display:flex;align-items:center;gap:5px;padding-bottom:9px">
          <input v-model="postsSched.no_tag" type="checkbox" /> 不限「面经」标签
        </label>
      </div>
      <div class="row" style="justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
        <div class="muted" style="font-size:12px">
          <span>上次执行：{{ fmtSchedTime(postsSched.last_run_at) }}</span>
          <span v-if="postsSched.last_summary"> · {{ postsSched.last_summary }}</span>
          <span v-if="postsSched.enabled && postsSched.next_run_at"> · 下次预计：{{ fmtSchedTime(postsSched.next_run_at) }}</span>
        </div>
        <div class="row">
          <button class="btn sm" :disabled="schedRunning || postsSched.running" @click="runScheduleNow">
            {{ schedRunning || postsSched.running ? '执行中…' : '立即执行一次' }}
          </button>
          <button class="btn primary sm" :disabled="schedSaving" @click="saveSchedule">
            {{ schedSaving ? '保存中…' : '保存定时设置' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="showCollect" class="card" style="margin-bottom:16px">
      <h3 class="card-title">低频增量采集 / 导入</h3>
      <p class="muted" style="margin-top:-4px">
        Web 侧强制保守参数：间隔 ≥ 2 秒、单轮详情 ≤ 10 篇、总请求 ≤ 16 次；命中限流立即停止。
      </p>
      <div class="row" style="margin-bottom:12px">
        <div class="field" style="flex:2"><label>搜索关键词</label><input v-model="collectForm.query" class="input" /></div>
        <div class="field" style="flex:0 0 90px"><label>详情篇数</label><input v-model.number="collectForm.max_details" type="number" min="1" max="10" class="input" /></div>
        <div class="field" style="flex:0 0 100px"><label>请求上限</label><input v-model.number="collectForm.max_requests" type="number" min="1" max="16" class="input" /></div>
        <div class="field" style="flex:0 0 90px"><label>间隔(秒)</label><input v-model.number="collectForm.delay" type="number" min="2" max="10" step="0.5" class="input" /></div>
        <label class="muted" style="display:flex;align-items:center;gap:5px;padding-bottom:9px">
          <input v-model="collectForm.no_tag" type="checkbox" /> 不限「面经」标签
        </label>
        <button class="btn primary" :disabled="busy" @click="runCollect">{{ busy ? '采集中…' : '开始采集' }}</button>
      </div>
      <div class="row">
        <div class="field" style="flex:3">
          <label>导入本地文件（JSON / CSV / Markdown / TXT / HTML，多个用逗号分隔）</label>
          <input v-model="importPath" class="input" placeholder="D:/project/.../posts.json" />
        </div>
        <button class="btn" :disabled="busy" @click="runImport">导入</button>
      </div>
      <div class="row" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border)">
        <span class="muted" style="flex:1">已标记有图但缺链接的帖子，可低频补原图直链（最多 5 篇 / 8 次请求，间隔 2s）</span>
        <button class="btn sm" :disabled="busy" @click="runRefreshImages">{{ busy ? '补图中…' : '补原图链接' }}</button>
      </div>
    </div>

    <section class="library-filters" aria-label="筛选帖子">
      <div class="filter-tabs" role="group" aria-label="内容类型">
        <button class="tab-chip" :aria-pressed="!contentTypes.length" @click="contentTypes = []; load()">
          全部 <span style="opacity:.6">{{ stats.posts }}</span>
        </button>
        <button v-for="(n, k) in props.stats.content_type" :key="k" class="tab-chip"
                :aria-pressed="contentTypes.includes(String(k))" @click="toggleTag(contentTypes, String(k))">
          {{ k }} <span style="opacity:.6">{{ n }}</span>
        </button>
      </div>
      <div class="filter-bar">
        <div class="filter-extra">
          <select class="select" aria-label="添加技术栈" @change="addTagFromSelect(techs, $event)">
            <option value="">+ 技术栈{{ techs.length ? ` (${techs.length})` : '' }}</option>
            <option v-for="(n, k) in props.stats.tech_stack" :key="k" :value="k">{{ techs.includes(String(k)) ? '✓ ' : '' }}{{ k }} ({{ n }})</option>
          </select>
          <select class="select" aria-label="添加公司" @change="addTagFromSelect(companies, $event)">
            <option value="">+ 公司{{ companies.length ? ` (${companies.length})` : '' }}</option>
            <option v-for="(n, k) in props.stats.companies" :key="k" :value="k">{{ companies.includes(String(k)) ? '✓ ' : '' }}{{ k }} ({{ n }})</option>
          </select>
        </div>
        <div class="season-row" role="group" aria-label="招聘季">
          <button class="season-chip" :aria-pressed="!seasons.length" @click="seasons = []; load()">全部招聘季</button>
          <button v-for="g in ['实习', '秋招', '春招', '未标注']" :key="g" class="season-chip"
                  :aria-pressed="seasons.includes(g)" @click="toggleTag(seasons, g)">
            {{ g }} <span>{{ props.stats.season_groups?.[g] || 0 }}</span>
          </button>
        </div>
        <button class="btn fav-chip" :aria-pressed="onlyFav" @click="onlyFav = !onlyFav; load()">
          <HubIcon name="bookmark" />我的收藏 {{ stats.favorites || favSet.size }}
        </button>
      </div>
      <div v-if="techs.length || companies.length" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px">
        <span v-for="t in techs" :key="'t-'+t" class="chip" style="cursor:pointer" @click="toggleTag(techs, t)">技术栈：{{ t }} ×</span>
        <span v-for="c in companies" :key="'c-'+c" class="chip" style="cursor:pointer" @click="toggleTag(companies, c)">公司：{{ c }} ×</span>
      </div>
    </section>

    <div class="profile-bar">
      <strong role="status">
        <template v-if="loading">加载中…</template>
        <template v-else-if="loadError">加载失败</template>
        <template v-else>
          {{ hasFilter() ? '筛选结果' : '全部帖子' }} · {{ total }} 篇
          <span v-if="total > items.length">（显示前 {{ items.length }} 篇）</span>
        </template>
      </strong>
      <button v-if="hasFilter()" class="text-action" @click="clearFilters">清空筛选</button>
      <span class="profile-bar-text" :title="profileText">{{ profileText }}</span>
      <template v-if="profileActive">
        <select
          v-model="minMatch"
          class="select"
          style="width:auto;padding:4px 8px;font-size:12px"
          aria-label="匹配度筛选"
          @change="onlyMatched = false; load()"
        >
          <option value="">全部匹配度</option>
          <option value="mid">中 + 强匹配</option>
          <option value="strong">仅强匹配</option>
        </select>
        <button class="btn sm" :aria-pressed="onlyMatched" :class="{ primary: onlyMatched }" @click="onlyMatched = !onlyMatched; if (onlyMatched) minMatch = ''; load()">
          有匹配
        </button>
        <button
          class="btn sm"
          :aria-pressed="sortBy === 'match'"
          :class="{ primary: sortBy === 'match' }"
          @click="sortBy = sortBy === 'match' ? 'latest' : 'match'; load()"
        >
          {{ sortBy === 'match' ? '按匹配度 ↓' : '按匹配排序' }}
        </button>
      </template>
      <button class="text-action" @click="emit('goProfile')">
        {{ profileActive ? '编辑画像' : '设置画像，查看匹配度' }}<HubIcon name="arrow" />
      </button>
    </div>

    <div v-if="loadError" class="card empty library-empty">
      <strong>暂时无法读取帖子</strong>
      <button class="btn" @click="load">重新加载</button>
    </div>
    <div v-else-if="!items.length && !loading" class="card empty library-empty">
      <HubIcon :name="hasFilter() ? 'search' : 'folder'" />
      <strong>{{ hasFilter() ? '没有匹配的帖子' : '帖子库还是空的' }}</strong>
      <button v-if="hasFilter()" class="btn" @click="clearFilters">清空筛选</button>
      <button v-else-if="!showCollect" class="btn primary" @click="showCollect = true">导入第一篇帖子</button>
    </div>
    <div v-else class="note-grid" :aria-busy="loading">
      <article v-for="p in items" :key="p.fingerprint" class="note-card" @click="openDetail(p.fingerprint)">
        <div class="note-cover" :class="[coverStyle(p), { 'has-img': p.images?.length }]">
          <img v-if="p.images?.length" class="cover-img" :src="p.images[0]" alt="" loading="lazy" />
          <div class="note-cover-top">
            <span class="cover-type tone-chip" :class="typeClass(p.content_type)">{{ p.content_type }}</span>
            <div class="cover-badges">
              <span v-if="seasonGroup(p) !== '未标注'" class="cover-season tone-chip"
                    :class="seasonClass(seasonGroup(p))">{{ seasonGroup(p) }}</span>
              <span v-if="p.images?.length" class="cover-img-count">{{ p.images.length }} 张图</span>
            </div>
          </div>
          <button class="cover-title"
                  @click.stop="openDetail(p.fingerprint)">{{ p.title || p.content_preview || '查看帖子' }}</button>
          <div class="cover-bottom">
            <span class="cover-tag">{{ coverTag(p) }}</span>
          </div>
        </div>
        <div class="note-body">
          <div v-if="p.match?.matched" class="note-match" :title="matchTitle(p.match)">
            <span class="match-badge" :class="matchLv(p.match)">✦ 匹配 {{ p.match.percent }}%</span>
            <span class="note-match-hint">{{ matchBrief(p.match) }}</span>
          </div>
          <div v-if="p.images?.length || p.content_preview" class="note-title" :class="{ headline: p.images?.length }">
            {{ p.images?.length ? (p.title || p.content_preview) : p.content_preview }}
          </div>
          <div class="note-tags">
            <span v-for="t in cardTags(p)" :key="t" class="note-tag" :class="{ hit: isHit(p, t) }">{{ t }}</span>
          </div>
          <div class="note-foot">
            <div class="note-author">
              <span class="avatar">{{ avatarChar(p.author) }}</span>
              <span>{{ p.author || '匿名' }}</span>
            </div>
            <button class="fav-btn" :class="{ on: favSet.has(p.fingerprint) }"
                    :aria-pressed="favSet.has(p.fingerprint)" :aria-label="`收藏 ${p.title}`"
                    :title="favSet.has(p.fingerprint) ? '取消收藏' : '收藏'"
                    @click.stop="toggleFav(p.fingerprint)">
              <HubIcon name="bookmark" />
            </button>
          </div>
          <div v-if="p.quality_flags.length" class="note-warn">⚠ {{ p.quality_flags.join('；') }}</div>
        </div>
      </article>
    </div>

    <div v-if="detail" class="modal-mask" @click.self="detail = null">
      <div class="modal">
        <div class="modal-head">
          <div style="flex:1">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
              <span class="avatar">{{ avatarChar(detail.author) }}</span>
              <strong style="font-size:13px">{{ detail.author || '匿名' }}</strong>
              <span class="muted">{{ detail.publish_time || '' }}</span>
              <button class="fav-btn" :class="{ on: favSet.has(detail.fingerprint) }"
                      @click.stop="toggleFav(detail.fingerprint)">
                <HubIcon name="bookmark" /> {{ favSet.has(detail.fingerprint) ? '已收藏' : '收藏' }}
              </button>
            </div>
            <h3>{{ detail.title }}</h3>
            <div style="margin-top:10px">
              <span class="chip tone-chip" :class="typeClass(detail.content_type)">{{ detail.content_type }}</span>
              <span v-if="seasonGroup(detail) !== '未标注'" class="chip tone-chip"
                    :class="seasonClass(seasonGroup(detail))">{{ seasonGroup(detail) }}</span>
              <span v-for="t in detail.job_tracks" :key="'t'+t" class="chip green" :class="{ hit: isHit(detail, t) }">{{ t }}</span>
              <span v-for="t in detail.tech_stack" :key="'s'+t" class="chip" :class="{ hit: isHit(detail, t) }">{{ t }}</span>
              <span v-for="c in detail.companies" :key="'c'+c" class="chip amber" :class="{ hit: isHit(detail, c) }">{{ c }}</span>
            </div>
            <div v-if="detail.match?.matched" class="detail-match">
              <span class="match-badge" :class="matchLv(detail.match)">✦ 匹配 {{ detail.match.percent }}%</span>
              <span class="muted">命中你的画像：{{ matchTitle(detail.match) }}</span>
            </div>
          </div>
          <button class="btn sm" @click="detail = null">关闭</button>
        </div>
        <div v-if="detail.images?.length" class="detail-ocr-bar">
          <span class="muted">
            {{ detail.ocr?.length
              ? `已摘录 ${detail.ocr.length} / ${detail.images.length} 张图的文字（本机离线 OCR）`
              : '正文在图片里？可以把图里的文字摘录出来（本机离线 OCR，单张约 5–10 秒）' }}
          </span>
          <button class="btn sm" :disabled="ocrBusy" @click="runOcr">
            {{ ocrBusy ? '识别中…' : (detail.ocr?.length ? '重新摘录' : '识图摘录') }}
          </button>
        </div>
        <div v-if="detail.ocr?.length" class="detail-ocr">
          <div class="detail-ocr-title">图片文字摘录（OCR）</div>
          <div v-for="o in detail.ocr" :key="o.image_url" class="detail-ocr-item">
            <div class="muted">图 {{ detail.images.indexOf(o.image_url) + 1 }}</div>
            <pre>{{ o.text }}</pre>
          </div>
        </div>
        <div v-if="detail.content_html" class="article md" v-html="detail.content_html" @click="onArticleClick"></div>
        <div v-else class="article plain">{{ detail.content }}</div>
        <div v-if="detail.url" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
          <a :href="detail.url" target="_blank" class="btn sm">查看原文 ↗</a>
        </div>
      </div>
    </div>

    <div v-if="viewerIndex !== null && viewerImages.length" class="lightbox" @click.self="closeViewer">
      <div class="lightbox-top">
        <span class="lightbox-count">{{ viewerIndex + 1 }} / {{ viewerImages.length }}</span>
        <span class="lightbox-hint">滚轮 / 点击放大 · 放大后拖动平移 · ← → 切换 · Esc 关闭</span>
        <div class="lightbox-tools">
          <button type="button" class="lightbox-btn" title="缩小 (-)" :disabled="zoom <= 1" @click.stop="zoomOut">−</button>
          <span class="lightbox-zoom">{{ Math.round(zoom * 100) }}%</span>
          <button type="button" class="lightbox-btn" title="放大 (+)" :disabled="zoom >= 4" @click.stop="zoomIn">＋</button>
          <button type="button" class="lightbox-btn" title="关闭 (Esc)" @click="closeViewer">✕</button>
        </div>
      </div>
      <button v-if="viewerImages.length > 1" type="button" class="lightbox-nav prev"
              title="上一张 (←)" aria-label="上一张" @click.stop="stepViewer(-1)">‹</button>
      <img ref="imgEl" class="lightbox-img" :class="{ zoomed: zoom > 1, dragging: !!drag?.active }"
           :src="viewerImages[viewerIndex]" :alt="'原帖图片 ' + (viewerIndex + 1)"
           :style="{ transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})` }"
           draggable="false"
           @wheel.prevent="onWheel"
           @pointerdown="onImgDown" @pointermove="onImgMove" @pointerup="onImgUp" @pointercancel="onImgUp"
           @dblclick.prevent />
      <button v-if="viewerImages.length > 1" type="button" class="lightbox-nav next"
              title="下一张 (→)" aria-label="下一张" @click.stop="stepViewer(1)">›</button>
      <div v-if="viewerImages.length > 1" class="lightbox-strip" @click.stop>
        <button v-for="(u, i) in viewerImages" :key="u" type="button" class="lightbox-thumb"
                :class="{ active: i === viewerIndex }" :title="'第 ' + (i + 1) + ' 张'"
                @click="viewerIndex = i; prepViewer(); preloadNeighbors()">
          <img :src="u" alt="" loading="lazy" />
        </button>
      </div>
    </div>
  </div>
</template>
