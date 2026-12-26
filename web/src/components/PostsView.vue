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
    <div class="page-head">
      <div>
        <h2>帖子库</h2>
        <p>共 {{ total }} 篇 · 按内容类型 / 岗位 / 技术栈 / 公司筛选，点击卡片看完整正文</p>
      </div>
      <div class="row">
        <button class="btn" @click="showCollect = !showCollect">小批量采集</button>
        <button class="btn primary" @click="load" :disabled="loading">{{ loading ? '加载中…' : '刷新' }}</button>
      </div>
    </div>

    <div v-if="showCollect" class="card">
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

    <div class="card" style="margin-bottom:16px">
      <div class="row">
        <div class="field" style="flex:2"><label>关键词</label><input v-model="q" class="input" placeholder="搜索标题或正文" @keyup.enter="load" /></div>
        <div class="field" style="flex:0 0 130px">
          <label>内容类型</label>
          <select v-model="contentType" class="select" @change="load">
            <option value="">全部</option>
            <option v-for="(n, k) in props.stats.content_type" :key="k" :value="k">{{ k }} ({{ n }})</option>
          </select>
        </div>
        <div class="field" style="flex:0 0 140px">
          <label>技术栈</label>
          <select v-model="tech" class="select" @change="load">
            <option value="">全部</option>
            <option v-for="(n, k) in props.stats.tech_stack" :key="k" :value="k">{{ k }} ({{ n }})</option>
          </select>
        </div>
        <div class="field" style="flex:0 0 130px">
          <label>公司</label>
          <select v-model="company" class="select" @change="load">
            <option value="">全部</option>
            <option v-for="(n, k) in props.stats.companies" :key="k" :value="k">{{ k }} ({{ n }})</option>
          </select>
        </div>
        <button class="btn primary" @click="load">筛选</button>
      </div>
    </div>

    <div v-if="!items.length" class="card empty">没有匹配的帖子</div>
    <div class="post-list">
      <div v-for="p in items" :key="p.fingerprint" class="card post-item" @click="openDetail(p.fingerprint)">
        <div class="post-title">{{ p.title }}</div>
        <div class="post-meta">
          <span class="chip blue">{{ p.content_type }}</span>
          {{ p.publish_time || '未标时间' }} · {{ p.author || '匿名' }}
          <span v-if="p.liked_count"> · 点赞 {{ p.liked_count }}</span>
          <span v-if="p.source_keyword"> · 关键词：{{ p.source_keyword }}</span>
        </div>
        <div>
          <span v-for="t in p.job_tracks" :key="'t'+t" class="chip green">{{ t }}</span>
          <span v-for="t in p.tech_stack.slice(0, 8)" :key="'s'+t" class="chip">{{ t }}</span>
          <span v-for="c in p.companies.slice(0, 4)" :key="'c'+c" class="chip amber">{{ c }}</span>
        </div>
        <div class="post-preview">{{ p.content_preview }}</div>
        <div v-if="p.quality_flags.length" class="quality">⚠ {{ p.quality_flags.join('；') }}</div>
      </div>
    </div>

    <div v-if="detail" class="modal-mask" @click.self="detail = null">
      <div class="modal">
        <div class="modal-head">
          <div>
            <h3>{{ detail.title }}</h3>
            <div class="post-meta" style="margin-top:6px">
              <span class="chip blue">{{ detail.content_type }}</span>
              {{ detail.publish_time }} · {{ detail.author }} · 点赞 {{ detail.liked_count }}
              <a v-if="detail.url" :href="detail.url" target="_blank" style="margin-left:8px">查看原文 ↗</a>
            </div>
            <div>
              <span v-for="t in detail.job_tracks" :key="t" class="chip green">{{ t }}</span>
              <span v-for="t in detail.tech_stack" :key="t" class="chip">{{ t }}</span>
              <span v-for="c in detail.companies" :key="c" class="chip amber">{{ c }}</span>
              <span v-for="s in detail.seasons" :key="s" class="chip">{{ s }}</span>
            </div>
          </div>
          <button class="btn sm" @click="detail = null">关闭</button>
        </div>
        <div class="article">{{ detail.content }}</div>
      </div>
    </div>
  </div>
</template>
