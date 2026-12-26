<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { api } from '../api'
import type { DiagnosisReport, Resume } from '../types'

const props = defineProps<{
  presetResumeId?: string | null
  presetVersion?: number | null
}>()
const emit = defineEmits<{ (e: 'toast', msg: string, err?: boolean): void }>()

const resumes = ref<Resume[]>([])
const mode = ref<'resume' | 'text'>('resume')
const resumeId = ref('')
const version = ref<number | null>(null)
const targetRole = ref('')
const text = ref('')
const report = ref<DiagnosisReport | null>(null)
const busy = ref(false)

async function loadResumes() {
  resumes.value = await api.listResumes()
  if (!resumeId.value && resumes.value.length) {
    resumeId.value = resumes.value[0].id
    targetRole.value = resumes.value[0].target_role
  }
}

async function runDiagnose() {
  busy.value = true
  try {
    report.value = await api.diagnose({
      content: mode.value === 'text' ? text.value : null,
      resume_id: mode.value === 'resume' ? resumeId.value : null,
      version: mode.value === 'resume' ? version.value : null,
      target_role: targetRole.value,
    })
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

watch(() => [props.presetResumeId, props.presetVersion], async ([rid, ver]) => {
  if (rid) {
    mode.value = 'resume'
    resumeId.value = String(rid)
    version.value = ver ? Number(ver) : null
    if (!resumes.value.length) await loadResumes()
    const r = resumes.value.find(x => x.id === rid)
    if (r) targetRole.value = r.target_role
    await runDiagnose()
  }
}, { immediate: true })

onMounted(async () => {
  await loadResumes()
  if (!props.presetResumeId && resumeId.value) {
    const r = resumes.value.find(x => x.id === resumeId.value)
    if (r) targetRole.value = r.target_role
  }
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>简历诊断</h2>
        <p>规则引擎 + 素材库范例检索 · 可解释、可回溯，不调用大模型</p>
      </div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom:12px">
        <div class="field" style="flex:0 0 180px">
          <label>输入来源</label>
          <select v-model="mode" class="select">
            <option value="resume">已保存的简历版本</option>
            <option value="text">直接粘贴文本</option>
          </select>
        </div>
        <div v-if="mode === 'resume'" class="field" style="flex:1">
          <label>选择简历</label>
          <select v-model="resumeId" class="select" @change="version = null">
            <option v-for="r in resumes" :key="r.id" :value="r.id">{{ r.title }} (v{{ r.current_version }})</option>
          </select>
        </div>
        <div v-if="mode === 'resume'" class="field" style="flex:0 0 140px">
          <label>版本（默认最新）</label>
          <select v-model="version" class="select">
            <option :value="null">当前版本</option>
            <option v-for="v in resumes.find(r => r.id === resumeId)?.versions ?? []" :key="v.version" :value="v.version">
              v{{ v.version }} · {{ v.note }}
            </option>
          </select>
        </div>
        <div class="field" style="flex:1">
          <label>目标岗位（用于匹配度检查）</label>
          <input v-model="targetRole" class="input" placeholder="如：AI应用开发 / 后端开发" />
        </div>
        <button class="btn primary" :disabled="busy" @click="runDiagnose">{{ busy ? '诊断中…' : '开始诊断' }}</button>
      </div>
      <div v-if="mode === 'text'" class="field">
        <label>简历正文</label>
        <textarea v-model="text" class="textarea" rows="10" placeholder="粘贴简历正文，建议保留「实习经历 / 项目经历」段落标题"></textarea>
      </div>
    </div>

    <template v-if="report">
      <div class="card" style="display:flex;align-items:center;gap:24px;flex-wrap:wrap">
        <div class="score-badge"><strong>{{ report.score }}</strong><span>/ 100</span></div>
        <div style="flex:1;min-width:220px">
          <div style="font-weight:600;margin-bottom:2px">规则自检结果</div>
          <div class="muted">{{ report.score_note }}</div>
        </div>
        <div class="row" style="gap:8px">
          <span class="chip">{{ report.summary.chars }} 字</span>
          <span class="chip">{{ report.summary.entries }} 条经历</span>
          <span class="chip green">量化覆盖 {{ Math.round(report.summary.quantified_ratio * 100) }}%</span>
          <span class="chip red">高 {{ report.summary.by_severity['高'] || 0 }}</span>
          <span class="chip amber">中 {{ report.summary.by_severity['中'] || 0 }}</span>
          <span class="chip">低 {{ report.summary.by_severity['低'] || 0 }}</span>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">逐条修改建议（{{ report.issues.length }}）</h3>
        <div v-if="!report.issues.length" class="empty">未命中规则问题；仍建议人工核对真实性与指标口径。</div>
        <div v-for="(i, idx) in report.issues" :key="idx" class="issue" :class="i.severity">
          <div class="issue-head">
            <span class="chip" :class="i.severity === '高' ? 'red' : i.severity === '中' ? 'amber' : 'blue'">{{ i.severity }}</span>
            <strong>{{ i.title }}</strong>
            <span class="code">{{ i.rule_id }}</span>
          </div>
          <div class="evidence">{{ i.evidence }}</div>
          <div class="suggestion">{{ i.suggestion }}</div>
          <div v-if="i.reference" class="reference">
            <div><strong>素材库写法参考：</strong>{{ i.reference.title }}
              <a v-if="i.reference.source_url" :href="i.reference.source_url" target="_blank" style="margin-left:6px">来源 ↗</a>
            </div>
            <blockquote>{{ i.reference.text }}</blockquote>
            <div class="muted" style="margin-top:4px">
              指标：<span v-for="m in i.reference.metrics" :key="m" class="chip amber">{{ m }}</span>
            </div>
          </div>
        </div>
      </div>
      <p class="muted">{{ report.method }} · 边界：只检查写法与口径，不判断经历真实性，也不能替代面试官评价。</p>
    </template>
    <div v-else class="card empty">选择简历或直接粘贴文本，点击「开始诊断」查看逐条建议</div>
  </div>
</template>
