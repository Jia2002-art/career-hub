<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from './api'
import type { Stats } from './types'
import PostsView from './components/PostsView.vue'
import StatsView from './components/StatsView.vue'
import ResumesView from './components/ResumesView.vue'
import GenerateView from './components/GenerateView.vue'
import DiagnoseView from './components/DiagnoseView.vue'

type Tab = 'posts' | 'stats' | 'resumes' | 'generate' | 'diagnose'
const TABS = ['posts', 'stats', 'resumes', 'generate', 'diagnose']
function initialTab(): Tab {
  const q = new URLSearchParams(window.location.search).get('tab') || ''
  return (TABS.includes(q) ? q : 'posts') as Tab
}
const tab = ref<Tab>(initialTab())
const stats = ref<Stats>({
  posts: 0, snippets: 0, content_type: {}, job_tracks: {}, tech_stack: {},
  companies: {}, seasons: {}, season_groups: {}, favorites: 0, with_images: 0, needs_ocr: 0, recent_imports: [],
})
const toastMsg = ref('')
const toastErr = ref(false)
const presetResumeId = ref<string | null>(null)
const presetVersion = ref<number | null>(null)
let toastTimer: number | undefined

async function refreshStats() {
  try {
    stats.value = await api.stats()
  } catch (e) {
    showToast(String(e), true)
  }
}

function showToast(msg: string, err = false) {
  toastMsg.value = msg
  toastErr.value = err
  window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => { toastMsg.value = '' }, 4500)
}

function goDiagnose(resumeId: string, version: number) {
  presetResumeId.value = null
  presetVersion.value = null
  presetResumeId.value = resumeId
  presetVersion.value = version
  tab.value = 'diagnose'
}

onMounted(refreshStats)
</script>

<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand">
        <h1>career-hub</h1>
        <span>实习 / 秋招素材与简历工作台</span>
      </div>
      <button class="nav-btn" :class="{ active: tab === 'posts' }" @click="tab = 'posts'">帖子库</button>
      <button class="nav-btn" :class="{ active: tab === 'stats' }" @click="tab = 'stats'">分类统计</button>
      <button class="nav-btn" :class="{ active: tab === 'resumes' }" @click="tab = 'resumes'">简历版本</button>
      <button class="nav-btn" :class="{ active: tab === 'generate' }" @click="tab = 'generate'">按风格生成</button>
      <button class="nav-btn" :class="{ active: tab === 'diagnose' }" @click="tab = 'diagnose'">简历诊断</button>
      <div class="sidebar-foot">
        <div>库存 {{ stats.posts }} 篇 · {{ stats.snippets }} 条片段</div>
        <div style="margin-top:4px">仅本机使用 · 公开内容整理</div>
      </div>
    </aside>

    <main class="main">
      <PostsView v-if="tab === 'posts'" :stats="stats" @refresh="refreshStats" @toast="showToast" />
      <StatsView v-else-if="tab === 'stats'" :stats="stats" />
      <ResumesView v-else-if="tab === 'resumes'" @toast="showToast" @diagnose="goDiagnose" />
      <GenerateView v-else-if="tab === 'generate'" @toast="showToast" />
      <DiagnoseView v-else :preset-resume-id="presetResumeId" :preset-version="presetVersion"
                    @toast="showToast" />
    </main>

    <div v-if="toastMsg" class="toast" :class="{ error: toastErr }">{{ toastMsg }}</div>
  </div>
</template>
