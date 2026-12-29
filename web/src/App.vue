<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from './api'
import type { Stats } from './types'
import HubIcon from './components/HubIcon.vue'
import PostsView from './components/PostsView.vue'
import ProfileView from './components/ProfileView.vue'
import StatsView from './components/StatsView.vue'
import ResumesView from './components/ResumesView.vue'
import GenerateView from './components/GenerateView.vue'
import DiagnoseView from './components/DiagnoseView.vue'
import ApplicationsView from './components/ApplicationsView.vue'
import AutofillProfileView from './components/AutofillProfileView.vue'
import JobsView from './components/JobsView.vue'
import ChatView from './components/ChatView.vue'

const navigation = [
  { title: '对话助手', links: [{ id: 'chat', label: 'AI 对话' }] },
  { title: '求职素材', links: [
    { id: 'posts', label: '帖子库' },
    { id: 'profile', label: '我的画像' },
    { id: 'stats', label: '分类统计' },
  ] },
  { title: '简历工作台', links: [
    { id: 'resumes', label: '简历版本' },
    { id: 'generate', label: '按风格生成' },
    { id: 'diagnose', label: '简历诊断' },
  ] },
  { title: '求职进度', links: [{ id: 'apps', label: '投递追踪' }] },
  { title: '职位机会', links: [
    { id: 'jobs', label: '职位推荐' },
    { id: 'autofill', label: '求职资料' },
  ] },
] as const

type Tab = typeof navigation[number]['links'][number]['id']
const menuOpen = ref(false)
function initialTab(): Tab {
  const q = new URLSearchParams(window.location.search).get('tab') || ''
  for (const group of navigation) {
    const match = group.links.find(link => link.id === q)
    if (match) return match.id
  }
  return 'posts'
}
const tab = ref<Tab>(initialTab())
// 当前页签同步到地址栏（?tab=xxx），刷新/复制链接都能回到同一页
watch(tab, (t) => {
  menuOpen.value = false
  window.scrollTo(0, 0)
  const url = new URL(window.location.href)
  if (t === 'posts') url.searchParams.delete('tab')
  else url.searchParams.set('tab', t)
  window.history.replaceState(null, '', url.pathname + url.search + url.hash)
})
const stats = ref<Stats>({
  posts: 0, snippets: 0, content_type: {}, job_tracks: {}, tech_stack: {},
  companies: {}, seasons: {}, season_groups: {}, favorites: 0, with_images: 0, needs_ocr: 0, recent_imports: [],
})
const toastMsg = ref('')
const toastErr = ref(false)
const presetResumeId = ref<string | null>(null)
const presetVersion = ref<number | null>(null)
const presetPostFingerprint = ref<string | null>(null)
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

function goPost(fingerprint: string) {
  presetPostFingerprint.value = null
  presetPostFingerprint.value = fingerprint
  tab.value = 'posts'
}

function isValidTab(id: string): id is Tab {
  return navigation.some(group => group.links.some(link => link.id === id))
}

function onPopState() {
  tab.value = initialTab()
}

let uiEvents: EventSource | null = null
onMounted(() => {
  refreshStats()
  window.addEventListener('popstate', onPopState)
  if (typeof EventSource !== 'undefined') {
    uiEvents = new EventSource('/api/ui/events')
    uiEvents.addEventListener('navigate', (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data || '{}')
        const next = String(data.tab || 'posts')
        if (isValidTab(next)) {
          tab.value = next
          window.dispatchEvent(new CustomEvent('career-hub:navigate', { detail: { tab: next } }))
          window.focus()
        }
      } catch {
        // ignore malformed event
      }
    })
  }
})
onUnmounted(() => {
  window.removeEventListener('popstate', onPopState)
  uiEvents?.close()
  uiEvents = null
})
</script>

<template>
  <div class="layout">
    <aside class="sidebar" @keydown.esc="menuOpen = false">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true"></span>
        <h1>Career Hub</h1>
        <button class="menu-toggle" aria-controls="navigation" :aria-expanded="menuOpen"
                :aria-label="menuOpen ? '关闭导航' : '打开导航'" @click="menuOpen = !menuOpen">
          <HubIcon :name="menuOpen ? 'close' : 'menu'" />
        </button>
      </div>
      <nav id="navigation" :class="{ open: menuOpen }" aria-label="主要导航">
        <section v-for="group in navigation" :key="group.title">
          <h2>{{ group.title }}</h2>
          <button v-for="link in group.links" :key="link.id" class="nav-btn"
                  :aria-current="tab === link.id ? 'page' : undefined" @click="tab = link.id; menuOpen = false">
            <HubIcon :name="link.id" />{{ link.label }}
          </button>
        </section>
      </nav>
      <div class="sidebar-foot">
        <HubIcon name="folder" />
        <div><strong>本地素材库</strong><br />{{ stats.posts }} 篇帖子 · {{ stats.snippets }} 条片段</div>
      </div>
    </aside>
    <button v-if="menuOpen" class="nav-backdrop" aria-label="关闭导航" @click="menuOpen = false"></button>

    <main class="main">
      <PostsView v-if="tab === 'posts'" :stats="stats" :preset-post-fingerprint="presetPostFingerprint"
                 @refresh="refreshStats" @toast="showToast" @go-profile="tab = 'profile'"
                 @consumed-preset="presetPostFingerprint = null" />
      <ProfileView v-else-if="tab === 'profile'" @toast="showToast" />
      <StatsView v-else-if="tab === 'stats'" :stats="stats" />
      <ResumesView v-else-if="tab === 'resumes'" @toast="showToast" @diagnose="goDiagnose" />
      <GenerateView v-else-if="tab === 'generate'" @toast="showToast" />
      <DiagnoseView v-else-if="tab === 'diagnose'" :preset-resume-id="presetResumeId" :preset-version="presetVersion"
                    @toast="showToast" />
      <ApplicationsView v-else-if="tab === 'apps'" @toast="showToast" />
      <JobsView v-else-if="tab === 'jobs'" @toast="showToast" @open-autofill="tab = 'autofill'" />
      <AutofillProfileView v-else-if="tab === 'autofill'" @toast="showToast" />
      <ChatView v-else @toast="showToast" @open-post="goPost" />
    </main>

    <div v-if="toastMsg" role="status" class="toast" :class="{ error: toastErr }">{{ toastMsg }}</div>
  </div>
</template>
