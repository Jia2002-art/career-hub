<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'
import type { Post, Stats } from '../types'

const props = defineProps<{ stats: Stats }>()
const emit = defineEmits<{ (e: 'refresh'): void; (e: 'toast', msg: string, err?: boolean): void }>()

const items = ref<Post[]>([])
const total = ref(0)
const loading = ref(false)
const q = ref('')
const contentType = ref('')
const season = ref('')
const tech = ref('')
const company = ref('')
const onlyFav = ref(false)
const favSet = ref<Set<string>>(new Set())
const detail = ref<Post | null>(null)
const showCollect = ref(false)
const importPath = ref('')
const busy = ref(false)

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
  return Boolean(q.value.trim() || contentType.value || season.value || tech.value || company.value || onlyFav.value)
}

function clearFilters() {
  q.value = ''
  contentType.value = ''
  season.value = ''
  tech.value = ''
  company.value = ''
  onlyFav.value = false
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
  loading.value = true
  try {
    const res = await api.posts({
      q: q.value.trim(),
      content_type: contentType.value,
      season: season.value,
      tech: tech.value,
      company: company.value,
      favorites_only: onlyFav.value,
      limit: 100,
    })
    items.value = res.items
    total.value = res.total
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    loading.value = false
  }
}

async function openDetail(fp: string) {
  try {
    detail.value = await api.postDetail(fp)
  } catch (e) {
    emit('toast', String(e), true)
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

onMounted(async () => {
  await loadFavorites()
  await load()
})
</script>

<template>
  <div>
    <div class="discover-head">
      <div class="search-pill">
        <span class="icon">⌕</span>
        <input v-model="q" placeholder="搜索面经、公司、技术栈、项目经历…" @keyup.enter="load" />
        <button class="btn sm primary" :disabled="loading" @click="load">{{ loading ? '…' : '搜索' }}</button>
      </div>
      <button class="btn" @click="showCollect = !showCollect">{{ showCollect ? '收起' : '采集 / 导入' }}</button>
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

    <div class="filter-bar">
      <div class="filter-tabs">
        <button class="tab-chip tone-chip t-all" :class="{ active: !contentType }" @click="contentType = ''; load()">
          全部 <span style="opacity:.6">{{ stats.posts }}</span>
        </button>
        <button v-for="(n, k) in props.stats.content_type" :key="k" class="tab-chip tone-chip"
                :class="[typeClass(String(k)), { active: contentType === k }]" @click="contentType = String(k); load()">
          {{ k }} <span style="opacity:.6">{{ n }}</span>
        </button>
      </div>
      <div class="filter-extra">
        <select v-model="tech" class="select" @change="load">
          <option value="">技术栈</option>
          <option v-for="(n, k) in props.stats.tech_stack" :key="k" :value="k">{{ k }} ({{ n }})</option>
        </select>
        <select v-model="company" class="select" @change="load">
          <option value="">公司</option>
          <option v-for="(n, k) in props.stats.companies" :key="k" :value="k">{{ k }} ({{ n }})</option>
        </select>
        <button v-if="hasFilter()" class="btn sm" @click="clearFilters">清除</button>
      </div>
    </div>

    <div class="season-row">
      <span class="muted" style="margin-right:2px">招聘季</span>
      <button class="season-chip tone-chip s-none" :class="{ active: !season }" @click="season = ''; load()">全部</button>
      <button v-for="g in ['实习', '秋招', '春招', '未标注']" :key="g" class="season-chip tone-chip"
              :class="[seasonClass(g), { active: season === g }]" @click="season = g; load()">
        {{ g }} <span style="opacity:.6">{{ props.stats.season_groups?.[g] || 0 }}</span>
      </button>
      <button class="season-chip tone-chip s-fav fav-chip" :class="{ active: onlyFav }" @click="onlyFav = !onlyFav; load()">
        ♥ 我的收藏 <span style="opacity:.7">{{ props.stats.favorites || favSet.size }}</span>
      </button>
    </div>

    <div v-if="!items.length" class="card empty">没有匹配的帖子</div>
    <div v-else class="note-grid">
      <article v-for="p in items" :key="p.fingerprint" class="note-card" @click="openDetail(p.fingerprint)">
        <div class="note-cover" :class="[coverStyle(p), { 'has-img': p.images?.length }]">
          <img v-if="p.images?.length" class="cover-img" :src="p.images[0]" alt="" loading="lazy" />
          <div class="note-cover-top">
            <span class="cover-type tone-chip" :class="typeClass(p.content_type)">{{ p.content_type }}</span>
            <div class="cover-badges">
              <span v-if="seasonGroup(p) !== '未标注'" class="cover-season tone-chip"
                    :class="seasonClass(seasonGroup(p))">{{ seasonGroup(p) }}</span>
              <span v-if="p.images?.length" class="cover-img-count">🖼 {{ p.images.length }}</span>
            </div>
          </div>
          <div v-if="!p.images?.length" class="cover-title">{{ p.title }}</div>
          <div class="cover-bottom">
            <span class="cover-tag">{{ coverTag(p) }}</span>
          </div>
        </div>
        <div class="note-body">
          <div class="note-title">{{ p.images?.length ? p.title : (p.content_preview || p.title) }}</div>
          <div class="note-tags">
            <span v-for="t in cardTags(p)" :key="t" class="note-tag">{{ t }}</span>
          </div>
          <div class="note-foot">
            <div class="note-author">
              <span class="avatar">{{ avatarChar(p.author) }}</span>
              <span>{{ p.author || '匿名' }}</span>
            </div>
            <button class="fav-btn" :class="{ on: favSet.has(p.fingerprint) }"
                    :title="favSet.has(p.fingerprint) ? '取消收藏' : '收藏'"
                    @click.stop="toggleFav(p.fingerprint)">
              {{ favSet.has(p.fingerprint) ? '♥' : '♡' }}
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
                {{ favSet.has(detail.fingerprint) ? '♥ 已收藏' : '♡ 收藏' }}
              </button>
            </div>
            <h3>{{ detail.title }}</h3>
            <div style="margin-top:10px">
              <span class="chip tone-chip" :class="typeClass(detail.content_type)">{{ detail.content_type }}</span>
              <span v-if="seasonGroup(detail) !== '未标注'" class="chip tone-chip"
                    :class="seasonClass(seasonGroup(detail))">{{ seasonGroup(detail) }}</span>
              <span v-for="t in detail.job_tracks" :key="'t'+t" class="chip green">{{ t }}</span>
              <span v-for="t in detail.tech_stack" :key="'s'+t" class="chip">{{ t }}</span>
              <span v-for="c in detail.companies" :key="'c'+c" class="chip amber">{{ c }}</span>
            </div>
          </div>
          <button class="btn sm" @click="detail = null">关闭</button>
        </div>
        <div v-if="detail.images?.length" class="detail-images">
          <a v-for="(u, i) in detail.images" :key="u" :href="u" target="_blank" rel="noopener"
             class="detail-img-link" :title="'查看原图 ' + (i + 1) + ' ↗'">
            <img :src="u" :alt="'原帖图片 ' + (i + 1)" loading="lazy" />
          </a>
        </div>
        <div class="article">{{ detail.content }}</div>
        <div v-if="detail.url" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
          <a :href="detail.url" target="_blank" class="btn sm">查看原文 ↗</a>
        </div>
      </div>
    </div>
  </div>
</template>
