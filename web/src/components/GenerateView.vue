<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import type { BuildResumeResult, Resume, ResumeStyle } from '../types'

const emit = defineEmits<{ (e: 'toast', msg: string, err?: boolean): void }>()

const styles = ref<ResumeStyle[]>([])
const resumes = ref<Resume[]>([])
const mode = ref<'resume' | 'text'>('resume')
const resumeId = ref('')
const version = ref<number | null>(null)
const text = ref('')
const targetRole = ref('')
const styleId = ref('backend-impact')
const result = ref<BuildResumeResult | null>(null)
const busy = ref(false)
const saving = ref(false)

const currentResume = computed(() => resumes.value.find(r => r.id === resumeId.value) || null)
const canGenerate = computed(() => (
  mode.value === 'text' ? text.value.trim().length >= 20 : !!resumeId.value
))

const KIND_LABEL: Record<string, string> = {
  metric: '缺量化指标',
  tech: '缺技术锚点',
  too_long: '超出篇幅',
  density: '条目过多',
}

function kindLabel(kind: string): string {
  return KIND_LABEL[kind] || kind
}

function styleName(id: string): string {
  return styles.value.find(s => s.id === id)?.name || id
}

async function loadStyles() {
  try {
    const data = await api.resumeStyles()
    styles.value = data.styles
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function loadResumes() {
  resumes.value = await api.listResumes()
  if (resumes.value.length && !resumes.value.some(r => r.id === resumeId.value)) {
    resumeId.value = resumes.value[0].id
    targetRole.value = targetRole.value || resumes.value[0].target_role
  }
}

async function generate() {
  if (!canGenerate.value) return
  busy.value = true
  try {
    result.value = await api.generateResume({
      content: mode.value === 'text' ? text.value : null,
      resume_id: mode.value === 'resume' ? resumeId.value : null,
      version: mode.value === 'resume' ? version.value : null,
      style_id: styleId.value,
      target_role: targetRole.value,
    })
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

function applyRecommended() {
  const rec = result.value?.recommended_style
  if (!rec) return
  styleId.value = rec
  generate()
}

async function copyMd() {
  if (!result.value) return
  try {
    await navigator.clipboard.writeText(result.value.markdown)
    emit('toast', '已复制 Markdown')
  } catch {
    emit('toast', '复制失败，请手动选中文本复制', true)
  }
}

const exportingPdf = ref(false)

function downloadMd() {
  if (!result.value) return
  const blob = new Blob([result.value.markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `resume_${result.value.style.id}.md`
  a.click()
  URL.revokeObjectURL(url)
}

async function downloadPdf() {
  if (!result.value || exportingPdf.value) return
  exportingPdf.value = true
  emit('toast', '正在使用 ZJU 模板生成 PDF，请稍候…')
  try {
    const blob = await api.exportDraftPdf({
      content: result.value.markdown,
      title: `简历_${result.value.style.id}`,
      target_role: targetRole.value,
      include_photo: true,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `resume_${result.value.style.id}.pdf`
    a.click()
    URL.revokeObjectURL(url)
    emit('toast', 'PDF 简历已导出')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    exportingPdf.value = false
  }
}

async function saveAsVersion() {
  if (!result.value) return
  saving.value = true
  const note = `按「${result.value.style.name}」生成`
  try {
    if (mode.value === 'resume' && resumeId.value) {
      const r = await api.saveVersion(resumeId.value, {
        content: result.value.markdown, note, target_role: targetRole.value,
      })
      await loadResumes()
      emit('toast', `已保存为 v${r.current_version}（原版本保留，可对比 / 回滚）`)
    } else {
      const r = await api.createResume({
        title: `我的简历 · ${result.value.style.name}`,
        content: result.value.markdown,
        target_role: targetRole.value,
        note,
      })
      await loadResumes()
      resumeId.value = r.id
      mode.value = 'resume'
      emit('toast', `已另存为新简历「${r.title}」v1`)
    }
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadStyles(), loadResumes()])
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>按风格生成简历</h2>
        <p>保留原有事实与数据，按目标岗位调整结构和措辞。</p>
      </div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom:12px">
        <div class="field" style="flex:0 0 168px">
          <label>输入来源</label>
          <select v-model="mode" class="select">
            <option value="resume">已保存的简历版本</option>
            <option value="text">直接粘贴草稿</option>
          </select>
        </div>
        <template v-if="mode === 'resume'">
          <div class="field" style="flex:1">
            <label>选择简历</label>
            <select v-model="resumeId" class="select" @change="version = null">
              <option v-for="r in resumes" :key="r.id" :value="r.id">{{ r.title }} (v{{ r.current_version }})</option>
            </select>
          </div>
          <div class="field" style="flex:0 0 150px">
            <label>版本（默认最新）</label>
            <select v-model="version" class="select">
              <option :value="null">当前版本</option>
              <option v-for="v in currentResume?.versions ?? []" :key="v.version" :value="v.version">
                v{{ v.version }} · {{ v.note }}
              </option>
            </select>
          </div>
        </template>
        <div class="field" style="flex:1">
          <label>目标岗位（用于推荐风格）</label>
          <input v-model="targetRole" class="input" placeholder="如：后端开发 / AI应用开发 / 校招" />
        </div>
        <button class="btn primary" :disabled="busy || !canGenerate" @click="generate">
          {{ busy ? '生成中…' : '按所选风格生成' }}
        </button>
      </div>
      <div v-if="mode === 'text'" class="field">
        <label>简历草稿（保留「实习经历 / 项目经历 / 专业技能」等段落标题，一条经历一行 - 开头）</label>
        <textarea v-model="text" class="textarea" rows="9"
                  placeholder="教育经历&#10;苏州大学 计算机技术 硕士 2023.09-2026.06&#10;实习经历&#10;- 负责开发 OCR 识别接口，引入 Redis 缓存，P95 从 620ms 降到 210ms"></textarea>
      </div>
      <div v-else-if="!resumes.length" class="muted">
        还没有保存的简历，去「简历版本」新建一份，或把上面的输入来源切到「直接粘贴草稿」。
      </div>
    </div>

    <div class="style-grid" role="group" aria-label="简历风格">
      <div v-for="s in styles" :key="s.id" class="style-card" role="button" tabindex="0"
           :class="{ active: styleId === s.id }" :aria-pressed="styleId === s.id"
           @click="styleId = s.id" @keydown.enter.prevent="styleId = s.id" @keydown.space.prevent="styleId = s.id">
        <span v-if="result && result.recommended_style === s.id" class="chip blue rec-badge">推荐</span>
        <h4>{{ s.name }}</h4>
        <div class="tagline">{{ s.tagline }}</div>
        <div class="row" style="gap:5px;margin-bottom:6px">
          <span v-for="t in s.suitable_for.slice(0, 3)" :key="t" class="note-tag">{{ t }}</span>
        </div>
        <ul>
          <li v-for="(r, i) in s.writing_rules.slice(0, 3)" :key="i">{{ r }}</li>
        </ul>
        <div class="limits">
          每条 ≤{{ s.max_bullet_chars }} 字 · 每段 ≤{{ s.max_bullets_per_section }} 条 ·
          删减：{{ s.drop_sections.length ? s.drop_sections.join(' / ') : '无' }}
        </div>
      </div>
    </div>

    <template v-if="result">
      <div class="card" style="display:flex;align-items:center;gap:18px;flex-wrap:wrap">
        <div style="flex:1;min-width:200px">
          <div style="font-weight:600">{{ result.style.name }}</div>
          <div class="muted">{{ result.style.id }} · 目标岗位 {{ result.target_role || '未填写' }}</div>
        </div>
        <div class="row" style="gap:6px">
          <span class="chip">{{ result.stats.chars_in }} → {{ result.stats.chars_out }} 字</span>
          <span class="chip">{{ result.stats.bullets }} 条要点</span>
          <span class="chip green">改写 {{ result.stats.rewritten_bullets }} 条</span>
          <span class="chip amber">待补 {{ result.stats.pending }} 项</span>
          <span v-if="result.stats.dropped_sections.length" class="chip red">
            删去 {{ result.stats.dropped_sections.join(' / ') }}
          </span>
        </div>
        <div class="row" style="gap:8px">
          <button class="btn" @click="copyMd">复制</button>
          <button class="btn" @click="downloadMd">下载 .md</button>
          <button class="btn" :disabled="exportingPdf" @click="downloadPdf">
            {{ exportingPdf ? '生成 PDF 中…' : '导出 PDF' }}
          </button>
          <button class="btn primary" :disabled="saving" @click="saveAsVersion">
            {{ saving ? '保存中…' : mode === 'resume' ? '保存为新版本' : '另存为新简历' }}
          </button>
        </div>
      </div>

      <div v-if="result.recommended_style && result.recommended_style !== result.style.id"
           class="card" style="padding:10px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap">
        <span class="muted" style="flex:1">
          按目标岗位「{{ result.target_role }}」更推荐 <strong>{{ styleName(result.recommended_style) }}</strong>
        </span>
        <button class="btn sm" @click="applyRecommended">切换到该风格重新生成</button>
      </div>

      <div class="gen-cols">
        <div class="card">
          <h3 class="card-title">生成结果</h3>
          <pre class="md-preview">{{ result.markdown }}</pre>
        </div>
        <div>
          <div class="card">
            <h3 class="card-title">待补清单（{{ result.pending.length }}）</h3>
            <div v-if="!result.pending.length" class="empty" style="padding:16px">没有发现缺口</div>
            <div v-else class="pending-list">
              <div v-for="(p, i) in result.pending" :key="i" class="pending-row">
                <span class="kind">{{ kindLabel(p.kind) }} · {{ p.section }}</span>
                <div>{{ p.reason }}</div>
                <div class="muted" style="margin-top:3px">{{ p.text }}</div>
              </div>
            </div>
          </div>
          <div class="card">
            <h3 class="card-title">逐条改写（{{ result.changes.length }}）</h3>
            <div v-if="!result.changes.length" class="empty" style="padding:16px">草稿已符合该风格，无需改写</div>
            <div v-else class="change-list">
              <div v-for="(c, i) in result.changes" :key="i" class="change-row">
                <div>
                  <span class="rule">{{ c.rule }} {{ c.rule_name }}</span>
                  <span class="muted"> · {{ c.section }}</span>
                </div>
                <div class="ba">
                  <div class="before">{{ c.before }}</div>
                  <div class="after">{{ c.after }}</div>
                </div>
                <div class="reason">{{ c.reason }}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p class="muted">{{ result.disclaimer }}</p>
    </template>
    <div v-else class="card empty">选择风格后点击「按所选风格生成」，这里会显示改写后的正文、逐条改写对照与待补清单</div>
  </div>
</template>
