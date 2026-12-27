<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import type {
  ProfileOptions, ProfileSuggestions, UserProfile,
} from '../types'

const emit = defineEmits<{ (e: 'toast', msg: string, err?: boolean): void }>()

type PickKey = 'target_roles' | 'tech_stack' | 'companies' | 'seasons' | 'content_types'

const PICK_FIELDS: Array<{ key: PickKey; label: string; hint: string }> = [
  { key: 'target_roles', label: '目标岗位', hint: '命中 +4/个，最多计 2 个（权重最高）' },
  { key: 'tech_stack', label: '技术栈', hint: '命中 +2/项，最多计 3 项' },
  { key: 'companies', label: '目标公司', hint: '命中 +2/家，最多计 2 家' },
  { key: 'seasons', label: '关注招聘季', hint: '命中 +2' },
  { key: 'content_types', label: '想看的内容类型', hint: '命中 +1' },
]

function blank(): UserProfile {
  return { target_roles: [], tech_stack: [], companies: [], seasons: [], content_types: [], keywords: [] }
}

function serialize(p: UserProfile): string {
  return JSON.stringify({
    target_roles: p.target_roles, tech_stack: p.tech_stack, companies: p.companies,
    seasons: p.seasons, content_types: p.content_types, keywords: p.keywords,
  })
}

const loading = ref(true)
const busy = ref(false)
const profile = ref<UserProfile>(blank())
const snapshot = ref(serialize(blank()))
const options = ref<ProfileOptions>({ target_roles: [], tech_stack: [], companies: [], content_types: [], seasons: [] })
const suggestions = ref<ProfileSuggestions | null>(null)
const matchedPosts = ref(0)
const kwInput = ref('')

const dirty = computed(() => serialize(profile.value) !== snapshot.value)
const isBlank = computed(() =>
  PICK_FIELDS.every(f => profile.value[f.key].length === 0) && profile.value.keywords.length === 0)
const summaryText = computed(() => {
  const p = profile.value
  const parts: string[] = []
  for (const f of PICK_FIELDS) {
    const vals = p[f.key]
    if (vals.length) parts.push(`${f.label}：${vals.join(' / ')}`)
  }
  if (p.keywords.length) parts.push(`关键词：${p.keywords.join(' / ')}`)
  return parts.join(' · ') || '（空）'
})

const pendingSuggestions = computed(() => {
  const s = suggestions.value
  if (!s) return []
  return PICK_FIELDS
    .map(f => ({ ...f, items: (s[f.key] || []).filter(it => !profile.value[f.key].includes(it.value)) }))
    .filter(f => f.items.length)
})

async function load() {
  loading.value = true
  try {
    const r = await api.getProfile()
    profile.value = { ...blank(), ...r.profile }
    snapshot.value = serialize(profile.value)
    if (r.options) options.value = r.options
    suggestions.value = r.suggestions || null
    matchedPosts.value = r.matched_posts || 0
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    loading.value = false
  }
}

function toggle(key: PickKey | 'keywords', value: string) {
  const list = profile.value[key]
  const i = list.indexOf(value)
  if (i >= 0) list.splice(i, 1)
  else list.push(value)
}

function addKeyword() {
  const parts = kwInput.value.split(/[,，、;；\n]/).map(s => s.trim()).filter(Boolean)
  for (const p of parts) {
    if (p.length > 30) continue
    if (!profile.value.keywords.includes(p)) profile.value.keywords.push(p)
  }
  kwInput.value = ''
}

function adopt(key: PickKey, value: string) {
  if (!profile.value[key].includes(value)) profile.value[key].push(value)
}

function adoptAll() {
  for (const f of PICK_FIELDS) {
    for (const it of suggestions.value?.[f.key] || []) adopt(f.key, it.value)
  }
}

function clearDraft() {
  profile.value = blank()
}

async function save() {
  busy.value = true
  try {
    const body: UserProfile = {
      target_roles: [...profile.value.target_roles],
      tech_stack: [...profile.value.tech_stack],
      companies: [...profile.value.companies],
      seasons: [...profile.value.seasons],
      content_types: [...profile.value.content_types],
      keywords: [...profile.value.keywords],
    }
    const r = await api.saveProfile(body)
    profile.value = { ...blank(), ...r.profile }
    snapshot.value = serialize(profile.value)
    matchedPosts.value = r.matched_posts || 0
    emit('toast', r.is_empty
      ? '画像已清空：帖子库不再显示匹配标记'
      : `画像已保存：${r.matched_posts ?? 0} 篇帖子命中，去帖子库看效果`)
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
        <h2>我的画像</h2>
        <p>保存偏好后，帖子库会显示匹配度并高亮相关标签。</p>
      </div>
      <div class="row" style="align-items:center">
        <span v-if="dirty" class="muted">有未保存的修改</span>
        <button class="btn" :disabled="busy || isBlank" @click="clearDraft">清空</button>
        <button class="btn primary" :disabled="!dirty || busy" @click="save">{{ busy ? '保存中…' : '保存画像' }}</button>
      </div>
    </div>

    <div v-if="loading" class="card empty">加载中…</div>
    <div v-else class="profile-layout">
      <div>
        <div class="card">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:4px">
            <h3 class="card-title" style="margin:0">求职偏好</h3>
            <span class="muted">{{ isBlank ? '画像为空' : `当前命中 ${matchedPosts} 篇` }}</span>
          </div>
          <p class="muted" style="margin:0 0 6px">
            {{ isBlank ? '选择感兴趣的标签，或采纳来自收藏的建议。' : summaryText }}
          </p>

          <div v-for="f in PICK_FIELDS" :key="f.key" class="profile-section">
            <div class="profile-section-head">
              <strong>{{ f.label }}</strong>
              <span class="muted">{{ f.hint }}</span>
              <span v-if="profile[f.key].length" class="muted">· 已选 {{ profile[f.key].length }}</span>
            </div>
            <div class="pick-row">
              <button v-for="o in options[f.key]" :key="o.value" type="button" class="pick-chip" :aria-pressed="profile[f.key].includes(o.value)"
                      :class="{ on: profile[f.key].includes(o.value) }" @click="toggle(f.key, o.value)">
                {{ o.value }} <span v-if="o.count" class="pick-count">{{ o.count }}</span>
              </button>
              <span v-if="!options[f.key].length" class="muted">（库内暂无此类标签）</span>
            </div>
          </div>

          <div class="profile-section">
            <div class="profile-section-head">
              <strong>关注关键词</strong>
              <span class="muted">在标题/正文里出现即命中，+1/个（最多计 3 个）</span>
            </div>
            <div v-if="profile.keywords.length" class="pick-row">
              <button v-for="k in profile.keywords" :key="k" type="button" class="pick-chip on"
                      title="点击移除" @click="toggle('keywords', k)">{{ k }} ✕</button>
            </div>
            <div class="row" style="margin-top:6px;align-items:center">
              <input v-model="kwInput" class="input" style="max-width:340px"
                     placeholder="如：大模型、开源、分布式（回车添加，逗号可分隔多个）" @keyup.enter="addKeyword" />
              <button class="btn sm" @click="addKeyword">添加</button>
            </div>
          </div>
        </div>
      </div>

      <div>
        <div class="card">
          <h3 class="card-title">收藏给的建议</h3>
          <template v-if="!suggestions || !suggestions.favorites_count">
            <div class="empty">还没有收藏</div>
            <p class="muted" style="margin:0">
              到帖子库点几篇 ♡ 收藏后，这里会按收藏帖聚合出岗位 / 技术栈 / 公司等偏好，点一下就能采纳进画像。
            </p>
          </template>
          <template v-else>
            <p class="muted" style="margin:-4px 0 12px">
              根据你收藏的 {{ suggestions.favorites_count }} 篇帖子聚合；只列出还没加进画像的项
            </p>
            <div v-if="!pendingSuggestions.length" class="empty">收藏里的偏好已全部采纳</div>
            <div v-for="grp in pendingSuggestions" :key="grp.key" class="suggest-group">
              <div class="muted" style="margin-bottom:4px">{{ grp.label }}</div>
              <div class="pick-row">
                <button v-for="it in grp.items" :key="it.value" type="button" class="pick-chip suggest"
                        :title="`收藏中出现 ${it.count} 次，点击加入画像`" @click="adopt(grp.key, it.value)">
                  + {{ it.value }} <span class="pick-count">×{{ it.count }}</span>
                </button>
              </div>
            </div>
            <button v-if="pendingSuggestions.length" class="btn sm" style="margin-top:8px" @click="adoptAll">全部采纳</button>
          </template>
        </div>

        <div class="card">
          <h3 class="card-title">匹配怎么算</h3>
          <ul class="profile-rules">
            <li>目标岗位命中 <b>+4</b>（最多 2 个）</li>
            <li>技术栈命中 <b>+2</b>（最多 3 个）</li>
            <li>目标公司命中 <b>+2</b>（最多 2 家）</li>
            <li>招聘季命中 <b>+2</b>、内容类型命中 <b>+1</b></li>
            <li>关键词命中 <b>+1</b>（最多 3 个）</li>
          </ul>
          <p class="muted" style="margin:8px 0 0">
            加权分 ÷ 12 折算成匹配度（封顶 100%）：≥66% 强、≥33% 中、其余弱。只做标记与高亮，不会改变帖子顺序。
          </p>
        </div>
      </div>
    </div>
  </div>
</template>
