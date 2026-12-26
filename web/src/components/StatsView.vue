<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'
import type { Snippet, Stats } from '../types'

const props = defineProps<{ stats: Stats }>()
const snippets = ref<Snippet[]>([])

function entries(record: Record<string, number>) {
  return Object.entries(record).sort((a, b) => b[1] - a[1])
}

onMounted(async () => {
  snippets.value = await api.snippets()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>分类统计与表达参考</h2>
        <p>多标签维度按「含该标签的帖子数」统计，可重叠；内容类型之和 = 帖子总数</p>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-box"><div class="num">{{ props.stats.posts }}</div><div class="label">入库帖子</div></div>
      <div class="stat-box"><div class="num">{{ snippets.length }}</div><div class="label">经历表达片段</div></div>
      <div class="stat-box"><div class="num">{{ props.stats.needs_ocr }}</div><div class="label">需补 OCR</div></div>
      <div class="stat-box"><div class="num">{{ Object.keys(props.stats.companies).length }}</div><div class="label">覆盖公司</div></div>
    </div>

    <div class="two-col">
      <div>
        <div class="card">
          <h3 class="card-title">内容类型（单标签）</h3>
          <div v-for="[k, v] in entries(props.stats.content_type)" :key="k" class="bar-row">
            <span class="name">{{ k }}</span>
            <div class="bar-track"><div class="bar-fill" :style="{ width: (v / Math.max(1, props.stats.posts) * 100) + '%' }"></div></div>
            <span class="val">{{ v }}</span>
          </div>
        </div>
        <div class="card">
          <h3 class="card-title">岗位方向</h3>
          <div v-for="[k, v] in entries(props.stats.job_tracks)" :key="k" class="bar-row">
            <span class="name">{{ k }}</span>
            <div class="bar-track"><div class="bar-fill" style="background:var(--green)" :style="{ width: (v / Math.max(1, props.stats.posts) * 100) + '%' }"></div></div>
            <span class="val">{{ v }}</span>
          </div>
        </div>
      </div>
      <div>
        <div class="card">
          <h3 class="card-title">技术栈 Top 20</h3>
          <div>
            <span v-for="[k, v] in entries(props.stats.tech_stack).slice(0, 20)" :key="k" class="chip blue">{{ k }} · {{ v }}</span>
          </div>
        </div>
        <div class="card">
          <h3 class="card-title">公司</h3>
          <div><span v-for="[k, v] in entries(props.stats.companies)" :key="k" class="chip amber">{{ k }} · {{ v }}</span></div>
        </div>
        <div class="card">
          <h3 class="card-title">最近导入记录</h3>
          <table style="width:100%;border-collapse:collapse;font-size:12px">
            <thead><tr style="text-align:left;color:var(--text-faint)"><th>来源</th><th>读入</th><th>入库</th><th>重复</th><th>时间</th></tr></thead>
            <tbody>
              <tr v-for="(r, i) in props.stats.recent_imports" :key="i" style="border-top:1px solid var(--border)">
                <td>{{ r.source }}</td><td>{{ r.total }}</td><td>{{ r.inserted }}</td><td>{{ r.duplicates }}</td>
                <td class="muted">{{ r.created_at }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="card">
      <h3 class="card-title">简历表达参考 · 实习 / 项目片段（{{ snippets.length }}）</h3>
      <p class="muted" style="margin-top:-6px">仅作写法与结构参考，不可照抄经历或指标；写进简历前核对本人真实职责与可复现证据。</p>
      <div v-if="!snippets.length" class="empty">暂无片段，导入简历点评 / 项目复盘类帖子后自动生成</div>
      <div v-for="s in snippets" :key="s.snippet_id" class="issue">
        <div class="issue-head">
          <span class="chip green">{{ s.kind }}</span>
          <strong>{{ s.post_title }}</strong>
          <span v-for="m in s.metrics" :key="m" class="chip amber">{{ m }}</span>
          <a v-if="s.source_url" :href="s.source_url" target="_blank" style="margin-left:auto;font-size:12px">来源 ↗</a>
        </div>
        <div class="suggestion">{{ s.text }}</div>
        <div><span v-for="t in s.tech_stack" :key="t" class="chip">{{ t }}</span></div>
      </div>
    </div>
  </div>
</template>
