<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import type { Resume, VersionDiff } from '../types'

const emit = defineEmits<{
  (e: 'toast', msg: string, err?: boolean): void
  (e: 'diagnose', resumeId: string, version: number): void
}>()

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

const versions = computed(() => selected.value?.versions ?? [])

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

onMounted(() => loadList())
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2>简历与版本管理</h2>
        <p>版本只增不改：每次保存生成新版本，支持历史查看、行级对比与回滚</p>
      </div>
      <button class="btn primary" @click="startNew">+ 新建简历</button>
    </div>

    <div class="two-col">
      <div class="card">
        <h3 class="card-title">我的简历（{{ resumes.length }}）</h3>
        <div v-if="!resumes.length" class="empty">还没有简历，在右侧填写后保存</div>
        <div v-for="r in resumes" :key="r.id" class="resume-item"
             :class="{ active: selected?.id === r.id }" @click="selectResume(r.id)">
          <div class="t">{{ r.title }}</div>
          <div class="m">{{ r.target_role || '未设目标岗位' }} · 当前 v{{ r.current_version }} · {{ r.updated_at }}</div>
        </div>
      </div>

      <div>
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
            <h3 class="card-title" style="margin:0">{{ selected ? `编辑 · ${selected.title}（当前 v${selected.current_version}）` : '新建简历' }}</h3>
            <div class="row">
              <button v-if="selected" class="btn sm" @click="emit('diagnose', selected.id, selected.current_version)">去诊断</button>
              <button v-if="selected" class="btn sm danger" @click="removeResume">删除</button>
            </div>
          </div>
          <div class="row" style="margin-bottom:12px">
            <div class="field" style="flex:1"><label>简历名称</label><input v-model="title" class="input" /></div>
            <div class="field" style="flex:1"><label>目标岗位</label><input v-model="targetRole" class="input" placeholder="如：AI应用开发 / 后端开发" /></div>
            <div class="field" style="flex:1"><label>本次版本备注</label><input v-model="note" class="input" placeholder="如：补充项目量化指标" /></div>
          </div>
          <div class="field" style="margin-bottom:12px">
            <label>简历正文（粘贴即可，保留「实习经历 / 项目经历」段落标题）</label>
            <textarea v-model="content" class="textarea" rows="14" placeholder="实习经历&#10;- 负责 ...，引入 ...，P95 从 ... 降至 ..."></textarea>
          </div>
          <button class="btn primary" :disabled="busy || content.trim().length < 10" @click="createOrSave">
            {{ busy ? '保存中…' : selected ? '保存为新版本' : '创建简历 (v1)' }}
          </button>
        </div>

        <div v-if="selected" class="card">
          <h3 class="card-title">版本历史（{{ versions.length }}）</h3>
          <div v-for="v in versions" :key="v.version" class="version-row"
               :class="{ active: v.version === selected.current_version }">
            <div>
              <span class="v">v{{ v.version }}</span>
              <span v-if="v.version === selected.current_version" class="chip blue" style="margin-left:6px">当前</span>
              <div class="m">{{ v.note }} · {{ v.created_at }}</div>
            </div>
            <div class="row" style="gap:6px">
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
  </div>
</template>
