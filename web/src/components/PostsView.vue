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
const tech = ref('')
const company = ref('')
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

function coverTag(p: Post): string {
  return p.companies[0] || p.tech_stack[0] || p.job_tracks[0] || '校招 / 实习'
}

function cardTags(p: Post): string[] {
  return [...p.tech_stack.slice(0, 3), ...p.job_tracks.slice(0, 1)].slice(0, 3)
}

function avatarChar(name: string): string {
  return (name || '匿').trim().slice(0, 1)
}

function hasFilter(): boolean {
  return Boolean(q.value.trim() || contentType.value || tech.value || company.value)
}

function clearFilters() {
  q.value = ''
  contentType.value = ''
  tech.value = ''
  company.value = ''
  load()
}

async function load() {
  loading.value = true
  try {
    const res = await api.posts({
      q: q.value.trim(),
      content_type: contentType.value,
      tech: tech.value,
      company: company.value,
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

onMounted(load)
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
    </div>

    <div class="filter-bar">
      <div class="filter-tabs">
        <button class="tab-chip" :class="{ active: !contentType }" @click="contentType = ''; load()">
          全部 <span style="opacity:.6">{{ stats.posts }}</span>
        </button>
        <button v-for="(n, k) in props.stats.content_type" :key="k" class="tab-chip"
                :class="{ active: contentType === k }" @click="contentType = String(k); load()">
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

    <div v-if="!items.length" class="card empty">没有匹配的帖子</div>
    <div v-else class="note-grid">
      <article v-for="p in items" :key="p.fingerprint" class="note-card" @click="openDetail(p.fingerprint)">
        <div class="note-cover" :class="coverStyle(p)">
          <span class="cover-type">{{ p.content_type }}</span>
          <div class="cover-title">{{ p.title }}</div>
          <span class="cover-tag">{{ coverTag(p) }}</span>
        </div>
        <div class="note-body">
          <div class="note-title">{{ p.content_preview || p.title }}</div>
          <div class="note-tags">
            <span v-for="t in cardTags(p)" :key="t" class="note-tag">{{ t }}</span>
          </div>
          <div class="note-foot">
            <div class="note-author">
              <span class="avatar">{{ avatarChar(p.author) }}</span>
              <span>{{ p.author || '匿名' }}</span>
            </div>
            <div class="note-like"><span class="heart">♥</span>{{ p.liked_count || '—' }}</div>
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
              <span v-if="detail.liked_count" class="muted">♥ {{ detail.liked_count }}</span>
            </div>
            <h3>{{ detail.title }}</h3>
            <div style="margin-top:10px">
              <span class="chip blue">{{ detail.content_type }}</span>
              <span v-for="t in detail.job_tracks" :key="'t'+t" class="chip green">{{ t }}</span>
              <span v-for="t in detail.tech_stack" :key="'s'+t" class="chip">{{ t }}</span>
              <span v-for="c in detail.companies" :key="'c'+c" class="chip amber">{{ c }}</span>
              <span v-for="s in detail.seasons" :key="'q'+s" class="chip">{{ s }}</span>
            </div>
          </div>
          <button class="btn sm" @click="detail = null">关闭</button>
        </div>
        <div class="article">{{ detail.content }}</div>
        <div v-if="detail.url" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
          <a :href="detail.url" target="_blank" class="btn sm">查看原文 ↗</a>
        </div>
      </div>
    </div>
  </div>
</template>
