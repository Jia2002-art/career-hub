<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import HubIcon from './HubIcon.vue'
import type { Resume, ResumeVersion, VersionDiff } from '../types'

const emit = defineEmits<{
  (e: 'toast', msg: string, err?: boolean): void
  (e: 'diagnose', resumeId: string, version: number): void
}>()

const MAX_PDF = 15 * 1024 * 1024

const resumes = ref<Resume[]>([])
const selected = ref<Resume | null>(null)
const title = ref('我的简历')
const targetRole = ref('')
const content = ref('')
const note = ref('')
const compareFrom = ref<number>(1)
const compareTo = ref<number>(1)
const diff = ref<VersionDiff | null>(null)
const busy = ref(false)
const uploading = ref(false)
const exportingPdf = ref(false)
const includePhoto = ref(true)
const dragOver = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const uploadTarget = ref<'new' | 'version'>('new')
const pdfViewer = ref<{ url: string; name: string; title: string; version: number } | null>(null)

const versions = computed(() => selected.value?.versions ?? [])
const currentVersion = computed<ResumeVersion | null>(
  () => versions.value.find(v => v.version === selected.value?.current_version) ?? null,
)

function fmtSize(n?: number): string {
  if (!n) return ''
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

async function loadList(selectId?: string) {
  resumes.value = await api.listResumes()
  const target = selectId ? resumes.value.find(r => r.id === selectId) : resumes.value[0]
  if (target) await selectResume(target.id)
  else selected.value = null
}

async function selectResume(id: string) {
  const r = await api.getResume(id)
  selected.value = r
  title.value = r.title
  targetRole.value = r.target_role
  const cur = r.versions?.find(v => v.version === r.current_version)
  content.value = cur?.content ?? ''
  note.value = ''
  diff.value = null
  const vs = r.versions ?? []
  compareTo.value = r.current_version
  compareFrom.value = vs.length > 1 ? vs[1].version : vs[0]?.version ?? 1
}

function startNew() {
  selected.value = null
  title.value = '我的简历'
  targetRole.value = ''
  content.value = ''
  note.value = ''
  diff.value = null
}

async function createOrSave() {
  if (!content.value.trim()) return
  busy.value = true
  try {
    if (!selected.value) {
      const r = await api.createResume({
        title: title.value,
        target_role: targetRole.value,
        content: content.value,
        note: note.value || '初始版本',
      })
      await loadList(r.id)
      emit('toast', `已创建「${r.title}」v1`)
    } else {
      const r = await api.saveVersion(selected.value.id, {
        title: title.value,
        target_role: targetRole.value,
        content: content.value,
        note: note.value,
      })
      await loadList(r.id)
      emit('toast', `已保存为 v${r.current_version}`)
    }
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    busy.value = false
  }
}

function loadVersion(v: { version: number; content: string; note: string }) {
  content.value = v.content
  note.value = `基于 v${v.version} 编辑`
  emit('toast', `已将 v${v.version} 载入编辑区，保存后会生成新版本`)
}

async function runCompare() {
  if (!selected.value || compareFrom.value === compareTo.value) return
  try {
    diff.value = await api.compare(selected.value.id, compareFrom.value, compareTo.value)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function runRollback(version: number) {
  if (!selected.value) return
  try {
    const r = await api.rollback(selected.value.id, version)
    await loadList(r.id)
    emit('toast', `已回滚 v${version} 的内容，保存为新版本 v${r.current_version}`)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

async function removeResume() {
  if (!selected.value || !confirm(`确定删除「${selected.value.title}」及其全部版本？`)) return
  try {
    await api.deleteResume(selected.value.id)
    startNew()
    await loadList()
    emit('toast', '已删除简历')
  } catch (e) {
    emit('toast', String(e), true)
  }
}

// ---- PDF 上传：新建简历 / 为当前简历新增版本 ----

function choosePdf(target: 'new' | 'version') {
  if (uploading.value || busy.value) return
  uploadTarget.value = target
  fileInput.value?.click()
}

function onPdfPicked(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) uploadPdf(file, uploadTarget.value)
}

function onDragLeave(e: DragEvent) {
  const el = e.currentTarget as HTMLElement
  if (!el.contains(e.relatedTarget as Node | null)) dragOver.value = false
}

async function onDrop(e: DragEvent) {
  dragOver.value = false
  const file = e.dataTransfer?.files?.[0]
  if (!file) return
  await uploadPdf(file, selected.value ? 'version' : 'new')
}

async function uploadPdf(file: File, target: 'new' | 'version') {
  if (uploading.value) return
  if (!/\.pdf$/i.test(file.name) && file.type !== 'application/pdf') {
    emit('toast', '只支持 PDF 文件（.pdf）', true)
    return
  }
  if (file.size === 0) {
    emit('toast', '文件是空的', true)
    return
  }
  if (file.size > MAX_PDF) {
    emit('toast', `PDF 超过 ${MAX_PDF / 1024 / 1024} MB 上限`, true)
    return
  }
  uploadTarget.value = target
  uploading.value = true
  try {
    const asVersion = target === 'version' && !!selected.value
    const keepTitle = !asVersion && !selected.value
      && title.value.trim() && title.value.trim() !== '我的简历'
    const res = asVersion && selected.value
      ? await api.uploadResumeVersion(selected.value.id, file, {
          filename: file.name,
          note: note.value.trim(),
        })
      : await api.uploadResume(file, {
          filename: file.name,
          title: keepTitle ? title.value.trim() : '',
          target_role: !selected.value ? targetRole.value.trim() : '',
        })
    await loadList(res.resume.id)
    const ex = res.extracted
    const detail = `${ex.pages} 页 · ${ex.chars} 字${ex.ocr_used ? ' · 扫描件 OCR' : ''}`
    emit('toast', asVersion
      ? `已上传 ${ex.filename}，保存为 v${res.resume.current_version}（${detail}）`
      : `已从 ${ex.filename} 创建「${res.resume.title}」（${detail}）`)
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    uploading.value = false
  }
}

// ---- 站内 PDF 原件查看 ----

function openPdf(v: ResumeVersion) {
  if (!selected.value || !v.has_file) return
  pdfViewer.value = {
    url: api.resumeVersionFileUrl(selected.value.id, v.version),
    name: v.file_name || `简历 v${v.version}.pdf`,
    title: selected.value.title,
    version: v.version,
  }
}

function closePdf() {
  pdfViewer.value = null
}

async function generatePdf(version: number) {
  if (!selected.value || exportingPdf.value) return
  exportingPdf.value = true
  emit('toast', '正在使用 ZJU 模板编译 PDF，请稍候…')
  try {
    const res = await api.exportResumeVersionPdf(selected.value.id, version, {
      attach: true,
      include_photo: includePhoto.value,
    })
    await loadList(selected.value.id)
    const fresh = versions.value.find(v => v.version === version)
    emit('toast', `PDF 已生成：${res.file_name}（${res.pages} 页 · ${fmtSize(res.size)}），已绑定为 v${version} 原件`)
    if (fresh) {
      openPdf(fresh)
    }
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    exportingPdf.value = false
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && pdfViewer.value) closePdf()
}

onMounted(() => {
  window.addEventListener('keydown', onKey)
  loadList()
})
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>简历版本</h2>
        <p>每次保存或回滚都会生成新版本，历史内容随时可查。</p>
      </div>
      <div class="row page-head-actions">
        <input ref="fileInput" type="file" accept="application/pdf,.pdf" style="display:none" @change="onPdfPicked" />
        <button class="btn" :disabled="uploading" @click="choosePdf('new')">
          <HubIcon name="upload" />{{ uploading ? '识别中…' : '导入 PDF' }}
        </button>
        <button class="btn primary" @click="startNew"><HubIcon name="plus" />新建简历</button>
      </div>
    </div>

    <div class="two-col">
      <div class="card">
        <h3 class="card-title">我的简历（{{ resumes.length }}）</h3>
        <div v-if="!resumes.length" class="empty">新建简历或导入 PDF 后，简历会显示在这里。</div>
        <div v-for="r in resumes" :key="r.id" class="resume-item"
             role="button" tabindex="0" :aria-pressed="selected?.id === r.id" :class="{ active: selected?.id === r.id }"
             @click="selectResume(r.id)" @keydown.enter.prevent="selectResume(r.id)" @keydown.space.prevent="selectResume(r.id)">
          <div class="t">{{ r.title }}</div>
          <div class="m">
            {{ r.target_role || '未设目标岗位' }} · 当前 v{{ r.current_version }}<template v-if="r.current_file_name"> · PDF</template> · {{ r.updated_at }}
          </div>
        </div>
      </div>

      <div>
        <div class="card" :class="{ 'drag-over': dragOver }"
             @dragover.prevent="dragOver = true" @dragleave="onDragLeave" @drop.prevent="onDrop">
          <div class="editor-heading">
            <h3 class="card-title" style="margin:0">
              {{ selected ? `编辑 · ${selected.title}（当前 v${selected.current_version}）` : '新建简历' }}
            </h3>
            <div class="row" style="gap:6px;align-items:center">
              <button v-if="selected" class="btn sm" :disabled="uploading" @click="choosePdf('version')">
                {{ uploading ? '识别中…' : '上传 PDF 存为新版本' }}
              </button>
              <button v-else class="btn sm" :disabled="uploading" @click="choosePdf('new')">
                {{ uploading ? '识别中…' : '上传 PDF 创建' }}
              </button>
              <button v-if="selected" class="btn sm" :disabled="exportingPdf"
                      @click="generatePdf(selected.current_version)">
                {{ exportingPdf ? '编译 PDF 中…' : '生成 PDF' }}
              </button>
              <button v-if="selected" class="btn sm" @click="emit('diagnose', selected.id, selected.current_version)">去诊断</button>
              <button v-if="selected" class="btn sm danger" @click="removeResume">删除</button>
            </div>
          </div>

          <div v-if="selected && currentVersion && currentVersion.has_file" class="pdf-banner">
            <span class="pdf-tag">PDF</span>
            <span class="pdf-banner-text">
              v{{ currentVersion.version }} 原件：{{ currentVersion.file_name }}
              <template v-if="currentVersion.file_pages"> · {{ currentVersion.file_pages }} 页</template>
              <template v-if="currentVersion.file_size"> · {{ fmtSize(currentVersion.file_size) }}</template>
              <template v-if="currentVersion.ocr_used"> · 扫描件 OCR 识别</template>
            </span>
            <button class="btn sm" @click="openPdf(currentVersion)">查看原件</button>
          </div>
          <div v-if="selected && currentVersion && currentVersion.has_file" class="pdf-tip muted">
            正文已从 PDF 自动提取，可直接诊断 / 对比 / 生成；手动改字后保存会生成新版本，旧版原件仍保留在版本历史
          </div>

          <div class="row" style="margin-bottom:12px">
            <div class="field" style="flex:1"><label>简历名称</label><input v-model="title" class="input" /></div>
            <div class="field" style="flex:1"><label>目标岗位</label><input v-model="targetRole" class="input" placeholder="如：AI应用开发 / 后端开发" /></div>
            <div class="field" style="flex:1"><label>本次版本备注</label><input v-model="note" class="input" placeholder="如：补充项目量化指标 / PDF 上传时作备注" /></div>
          </div>
          <div class="field" style="margin-bottom:12px">
            <label>简历正文（粘贴文本，或上传 PDF 自动提取；保留「实习经历 / 项目经历」段落标题）</label>
            <textarea v-model="content" class="textarea" rows="14" placeholder="实习经历&#10;- 负责 ...，引入 ...，P95 从 ... 降至 ..."></textarea>
          </div>
          <div class="row" style="align-items:center">
            <button class="btn primary" :disabled="busy || uploading || content.trim().length < 10" @click="createOrSave">
              {{ busy ? '保存中…' : selected ? '保存为新版本' : '创建简历 (v1)' }}
            </button>
            <label class="muted" style="display:inline-flex;align-items:center;gap:5px;font-size:12px">
              <input v-model="includePhoto" type="checkbox" /> 生成 PDF 时带证件照
            </label>
            <span class="muted">支持把简历 PDF 拖进本卡片或点上方上传（≤ 15 MB）</span>
          </div>
        </div>

        <div v-if="selected" class="card">
          <h3 class="card-title">版本历史（{{ versions.length }}）</h3>
          <div v-for="v in versions" :key="v.version" class="version-row"
               :class="{ active: v.version === selected.current_version }">
            <div>
              <span class="v">v{{ v.version }}</span>
              <span v-if="v.version === selected.current_version" class="chip blue" style="margin-left:6px">当前</span>
              <span v-if="v.has_file" class="pdf-chip" :title="`PDF 原件：${v.file_name}`">
                <span class="pdf-tag">PDF</span>
                <template v-if="v.file_pages">{{ v.file_pages }} 页</template>
                <template v-if="v.file_size"> · {{ fmtSize(v.file_size) }}</template>
                <template v-if="v.ocr_used"> · OCR</template>
              </span>
              <div class="m">{{ v.note }} · {{ v.created_at }}</div>
            </div>
            <div class="row" style="gap:6px;align-items:center">
              <button v-if="v.has_file" class="btn sm" @click="openPdf(v)">查看原件</button>
              <button class="btn sm" :disabled="exportingPdf" @click="generatePdf(v.version)">
                {{ exportingPdf ? '编译中…' : (v.has_file ? '重出 PDF' : '生成 PDF') }}
              </button>
              <button class="btn sm" @click="loadVersion(v)">载入编辑</button>
              <button v-if="v.version !== selected.current_version" class="btn sm" @click="runRollback(v.version)">回滚到此版</button>
            </div>
          </div>
        </div>

        <div v-if="selected && versions.length > 1" class="card">
          <h3 class="card-title">版本对比</h3>
          <div class="row" style="margin-bottom:12px">
            <div class="field" style="max-width:160px">
              <label>基准版本</label>
              <select v-model.number="compareFrom" class="select">
                <option v-for="v in versions" :key="v.version" :value="v.version">v{{ v.version }}</option>
              </select>
            </div>
            <div class="field" style="max-width:160px">
              <label>对比版本</label>
              <select v-model.number="compareTo" class="select">
                <option v-for="v in versions" :key="v.version" :value="v.version">v{{ v.version }}</option>
              </select>
            </div>
            <button class="btn primary" :disabled="compareFrom === compareTo" @click="runCompare">对比</button>
          </div>
          <div v-if="diff" class="diff-box">
            <div v-for="(l, i) in diff.lines" :key="i" class="diff-line" :class="l.type">
              {{ l.type === 'add' ? '+' : l.type === 'del' ? '-' : ' ' }} {{ l.text }}
            </div>
          </div>
          <div v-if="diff" class="muted" style="margin-top:8px">新增 {{ diff.added }} 行 · 删除 {{ diff.deleted }} 行</div>
        </div>
      </div>
    </div>

    <div v-if="pdfViewer" class="modal-mask pdf-mask" @click.self="closePdf">
      <div class="pdf-modal">
        <div class="pdf-modal-head">
          <div class="pdf-modal-title">
            <strong>{{ pdfViewer.name }}</strong>
            <span class="muted">{{ pdfViewer.title }} · v{{ pdfViewer.version }}</span>
          </div>
          <div class="row" style="gap:6px;align-items:center">
            <a class="btn sm" :href="pdfViewer.url" target="_blank" rel="noopener">新标签打开</a>
            <a class="btn sm" :href="pdfViewer.url + '?download=1'" download>下载</a>
            <button class="btn sm" @click="closePdf">关闭（Esc）</button>
          </div>
        </div>
        <iframe class="pdf-frame" :src="pdfViewer.url" :title="pdfViewer.name"></iframe>
      </div>
    </div>
  </div>
</template>
