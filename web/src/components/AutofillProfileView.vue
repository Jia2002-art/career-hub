<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import type {
  AwardItem, CertificationItem, CustomSection, EducationItem, ExperienceItem, LocalAssetSlot, ProjectItem, Resume,
} from '../types'

const emit = defineEmits<{ toast: [msg: string, err?: boolean] }>()

type SectionTab = 'basic' | 'education' | 'experience' | 'projects' | 'skills' | `sec:${string}`
const activeTab = ref<SectionTab>('basic')
const loading = ref(true)
const saving = ref(false)
const importing = ref(false)
const resumes = ref<Resume[]>([])
const newSkill = ref('')
interface EditableSectionItem {
  id: string
  title: string
  fieldRows: Array<{ key: string; value: string }>
}
interface EditableCustomSection {
  id: string
  title: string
  items: EditableSectionItem[]
}
const customSections = ref<EditableCustomSection[]>([])
const activeCustomSection = computed(() => {
  if (!activeTab.value.startsWith('sec:')) return null
  const id = activeTab.value.slice(4)
  return customSections.value.find(s => s.id === id) || null
})

const form = ref({
  name: '', gender: '', phone: '', email: '', birthday: '', political_status: '',
  wechat: '', ethnicity: '', hometown: '', id_card: '',
  school: '', major: '', degree: '', graduation_year: '',
  target_city: '', current_city: '', target_position: '', referral_code: '',
  available_time: '', github: '', self_evaluation: '', hobbies: '', resume_id: '',
})
const education = ref<EducationItem[]>([])
const experience = ref<ExperienceItem[]>([])
const projects = ref<ProjectItem[]>([])
const awards = ref<AwardItem[]>([])
const certifications = ref<CertificationItem[]>([])
const skills = ref<string[]>([])
const basicExtraRows = ref<Array<{ key: string; value: string }>>([])
const itemExtras = ref<Record<string, Array<{ key: string; value: string }>>>({})
const localAssets = ref<Partial<Record<LocalAssetSlot, { exists: boolean; file_name: string }>>>({})
const assetSlots: Array<{ slot: LocalAssetSlot; label: string; accept: string; hint: string }> = [
  { slot: 'id_card_front', label: '身份证人像面', accept: 'image/*', hint: '图片' },
  { slot: 'id_card_back', label: '身份证国徽面', accept: 'image/*', hint: '图片' },
  { slot: 'photo', label: '证件照 / 个人照片', accept: 'image/*', hint: '图片' },
  { slot: 'transcript', label: '成绩单', accept: '.pdf,image/*', hint: 'PDF / 图片' },
  { slot: 'enrollment_report', label: '学籍验证报告', accept: '.pdf,image/*', hint: 'PDF / 图片' },
]

async function handleAssetUpload(slot: LocalAssetSlot, label: string, event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    const res = await api.uploadLocalAsset(slot, file)
    localAssets.value = res.local_assets || {}
    emit('toast', `已保存「${label}」（仅存本机）`)
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    input.value = ''
  }
}

async function handleAssetDelete(slot: LocalAssetSlot, label: string) {
  try {
    const res = await api.deleteLocalAsset(slot)
    localAssets.value = res.local_assets || {}
    emit('toast', `已移除「${label}」`)
  } catch (e) {
    emit('toast', String(e), true)
  }
}

function getExtraRows(id: string): Array<{ key: string; value: string }> {
  if (!itemExtras.value[id]) itemExtras.value[id] = []
  return itemExtras.value[id]
}
function addItemExtra(id: string) {
  getExtraRows(id).push({ key: '', value: '' })
}
function collectItemExtra(id: string): Record<string, string> | undefined {
  const rows = itemExtras.value[id] || []
  const out: Record<string, string> = {}
  for (const r of rows) {
    const k = r.key.trim()
    const v = r.value.trim()
    if (k && v) out[k] = v
  }
  return Object.keys(out).length ? out : undefined
}

function uid(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

async function loadAll() {
  loading.value = true
  try {
    const [res, rList] = await Promise.all([api.autofillProfile(), api.listResumes()])
    resumes.value = rList
    const p = res.profile
    localAssets.value = res.local_assets || {}
    form.value = {
      name: p.name || '', gender: p.gender || '', phone: p.phone || '', email: p.email || '',
      birthday: p.birthday || '', political_status: p.political_status || '',
      wechat: p.wechat || '', ethnicity: p.ethnicity || '', hometown: p.hometown || '',
      id_card: p.id_card || '', school: p.school || '', major: p.major || '',
      degree: p.degree || '', graduation_year: p.graduation_year || '',
      target_city: p.target_city || '', current_city: p.current_city || '',
      target_position: p.target_position || '', referral_code: p.referral_code || '',
      available_time: p.available_time || '', github: p.github || '',
      self_evaluation: p.self_evaluation || '', hobbies: p.hobbies || '',
      resume_id: p.resume_id || '',
    }
    education.value = (p.education || []).map(x => ({ ...x }))
    experience.value = (p.experience || []).map(x => ({ ...x }))
    projects.value = (p.projects || []).map(x => ({ ...x }))
    awards.value = (p.awards || []).map(x => ({ ...x }))
    certifications.value = (p.certifications || []).map(x => ({ ...x }))
    skills.value = [...(p.skills || [])]
    basicExtraRows.value = Object.entries(p.basic_extra_fields || {}).map(([key, value]) => ({ key, value }))
    const nextItemExtras: Record<string, Array<{ key: string; value: string }>> = {}
    for (const arr of [education.value, experience.value, projects.value, awards.value]) {
      for (const it of arr as Array<{ id: string; extraFields?: Record<string, string> }>) {
        if (it.id && it.extraFields && Object.keys(it.extraFields).length) {
          nextItemExtras[it.id] = Object.entries(it.extraFields).map(([key, value]) => ({ key, value }))
        }
      }
    }
    itemExtras.value = nextItemExtras
    customSections.value = (p.custom_sections || []).map((s: CustomSection) => ({
      id: s.id || uid('sec'),
      title: s.title || '未命名大项',
      items: (s.items || []).map(it => ({
        id: it.id || uid('item'),
        title: it.title || '',
        fieldRows: Object.entries(it.fields || {}).map(([key, value]) => ({ key, value })),
      })),
    }))
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    loading.value = false
  }
}

function addEducation() {
  education.value.push({
    id: uid('edu'), school: '', college: '', educationType: '统招全日制',
    major: '', degree: '硕士', startDate: '', endDate: '', gpa: '', ranking: '', majorCourses: '',
  })
}
function addExperience() {
  experience.value.push({ id: uid('exp'), company: '', position: '', startDate: '', endDate: '', description: '' })
}
function addProject() {
  projects.value.push({ id: uid('proj'), name: '', role: '', startDate: '', endDate: '', description: '' })
}
function addAward() {
  awards.value.push({ id: uid('award'), name: '', role: '', date: '', description: '' })
}
function addCert() {
  certifications.value.push({ id: uid('cert'), name: '', issuer: '', date: '', credentialId: '' })
}
function addSkill() {
  const s = newSkill.value.trim()
  if (!s) return
  if (!skills.value.includes(s)) skills.value.push(s)
  newSkill.value = ''
}
function addBasicExtraRow() {
  basicExtraRows.value.push({ key: '', value: '' })
}
function addCustomSection() {
  const title = window.prompt('输入新大项名称（如：语言能力、论文发表、校园经历）：')?.trim()
  if (!title) return
  const existing = customSections.value.find(s => s.title === title)
  if (existing) {
    activeTab.value = `sec:${existing.id}`
    return
  }
  const sec: EditableCustomSection = {
    id: uid('sec'),
    title,
    items: [{ id: uid('item'), title: '第1项', fieldRows: [{ key: '', value: '' }] }],
  }
  customSections.value.push(sec)
  activeTab.value = `sec:${sec.id}`
}
function removeCustomSection(id: string) {
  const idx = customSections.value.findIndex(s => s.id === id)
  if (idx >= 0) customSections.value.splice(idx, 1)
  activeTab.value = 'basic'
}
function addSectionItem(sec: EditableCustomSection) {
  sec.items.push({ id: uid('item'), title: `第${sec.items.length + 1}项`, fieldRows: [{ key: '', value: '' }] })
}
function addSectionField(item: EditableSectionItem) {
  item.fieldRows.push({ key: '', value: '' })
}

async function importFromResume() {
  importing.value = true
  try {
    const res = await api.importResumeToAutofill(form.value.resume_id)
    if (res.education?.length) {
      education.value = res.education.map((e, i) => ({
        id: e.id || uid(`edu${i}`), school: e.school || '', college: e.college || '',
        educationType: e.educationType || '统招全日制', major: e.major || '', degree: e.degree || '',
        startDate: e.startDate || '', endDate: e.endDate || '', gpa: e.gpa || '',
        ranking: e.ranking || '', majorCourses: e.majorCourses || '',
      }))
    }
    if (res.experience?.length) {
      experience.value = res.experience.map((e, i) => ({
        id: e.id || uid(`exp${i}`), company: e.company || '', position: e.position || '',
        startDate: e.startDate || '', endDate: e.endDate || '', description: e.description || '',
      }))
    }
    if (res.projects?.length) {
      projects.value = res.projects.map((e, i) => ({
        id: e.id || uid(`proj${i}`), name: e.name || '', role: e.role || '',
        startDate: e.startDate || '', endDate: e.endDate || '', description: e.description || '',
      }))
    }
    if (res.skills?.length) {
      skills.value = Array.from(new Set([...skills.value, ...res.skills]))
    }
    emit('toast', `已从「${res.resume_title || '当前简历'}」导入：教育 ${res.education.length} · 实习 ${res.experience.length} · 项目 ${res.projects.length} · 技能 ${res.skills.length}（请核对后点保存）`)
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    importing.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const basic_extra_fields: Record<string, string> = {}
    for (const r of basicExtraRows.value) {
      const k = r.key.trim()
      const v = r.value.trim()
      if (k && v) basic_extra_fields[k] = v
    }
    // 同步首段教育经历到扁平字段，保持旧版填表兼容
    const firstEdu = education.value[0]
    const payload = {
      ...form.value,
      school: form.value.school || firstEdu?.school || '',
      major: form.value.major || firstEdu?.major || '',
      degree: form.value.degree || firstEdu?.degree || '',
      graduation_year: form.value.graduation_year || firstEdu?.endDate || '',
      basic_extra_fields,
      custom_fields: {},
      custom_sections: customSections.value
        .filter(s => s.title.trim())
        .map(s => ({
          id: s.id,
          title: s.title.trim(),
          items: s.items.map(it => {
            const fields: Record<string, string> = {}
            for (const row of it.fieldRows) {
              const k = row.key.trim()
              const v = row.value.trim()
              if (k && v) fields[k] = v
            }
            return { id: it.id, title: it.title.trim(), fields }
          }).filter(it => it.title || Object.keys(it.fields).length > 0),
        })),
      education: education.value.map(x => ({ ...x, extraFields: collectItemExtra(x.id) })),
      experience: experience.value.map(x => ({ ...x, extraFields: collectItemExtra(x.id) })),
      projects: projects.value.map(x => ({ ...x, extraFields: collectItemExtra(x.id) })),
      awards: awards.value.map(x => ({ ...x, extraFields: collectItemExtra(x.id) })),
      certifications: certifications.value,
      skills: skills.value,
    }
    await api.saveAutofillProfile(payload)
    emit('toast', '求职资料已保存！在浏览器扩展点「⬇ 同步 Career Hub」即可一键同步')
  } catch (e) {
    emit('toast', String(e), true)
  } finally {
    saving.value = false
  }
}

onMounted(loadAll)
</script>

<template>
  <div class="af-page">
    <div class="page-head">
      <div>
        <h2>求职资料库（网申自动填表数据源）</h2>
        <p class="muted">
          数据全部存在本机 <code>data/autofill_profile.json</code>；保存后在 Edge 扩展点「⬇ 同步 Career Hub」即可同步全部多段经历与最新 PDF。
        </p>
      </div>
      <div class="row">
        <button class="btn ghost" :disabled="importing || loading" @click="importFromResume">
          {{ importing ? '解析中…' : '✨ 从当前简历导入经历' }}
        </button>
        <button class="btn primary" :disabled="saving || loading" @click="save">
          {{ saving ? '保存中…' : '保存全部资料' }}
        </button>
      </div>
    </div>

    <div class="filter-tabs" style="margin-bottom:14px">
      <button class="tab-chip" :aria-pressed="activeTab === 'basic'" @click="activeTab = 'basic'">基本信息</button>
      <button class="tab-chip" :aria-pressed="activeTab === 'education'" @click="activeTab = 'education'">
        教育经历 <span style="opacity:.6">{{ education.length }}</span>
      </button>
      <button class="tab-chip" :aria-pressed="activeTab === 'experience'" @click="activeTab = 'experience'">
        实习 / 工作 <span style="opacity:.6">{{ experience.length }}</span>
      </button>
      <button class="tab-chip" :aria-pressed="activeTab === 'projects'" @click="activeTab = 'projects'">
        项目经历 <span style="opacity:.6">{{ projects.length }}</span>
      </button>
      <button class="tab-chip" :aria-pressed="activeTab === 'skills'" @click="activeTab = 'skills'">
        技能与奖项 <span style="opacity:.6">{{ skills.length + awards.length }}</span>
      </button>
      <button
        v-for="sec in customSections"
        :key="sec.id"
        class="tab-chip"
        :aria-pressed="activeTab === `sec:${sec.id}`"
        @click="activeTab = `sec:${sec.id}`"
      >
        {{ sec.title }} <span style="opacity:.6">{{ sec.items.length }}</span>
      </button>
      <button class="tab-chip" style="border-style:dashed" @click="addCustomSection">+ 新建大项</button>
    </div>

    <div v-if="loading" class="card muted">加载中…</div>

    <!-- 基本信息 -->
    <div v-else-if="activeTab === 'basic'" class="card">
      <h3 class="card-title">个人基本信息与求职意向</h3>
      <div class="form-grid">
        <label><span>姓名</span><input v-model="form.name" placeholder="如：张三" /></label>
        <label><span>性别</span><input v-model="form.gender" placeholder="男 / 女" /></label>
        <label><span>出生年月</span><input v-model="form.birthday" placeholder="如：2002-05" /></label>
        <label><span>手机号</span><input v-model="form.phone" placeholder="11 位手机号" /></label>
        <label><span>邮箱</span><input v-model="form.email" placeholder="name@example.com" /></label>
        <label><span>微信号</span><input v-model="form.wechat" placeholder="微信号" /></label>
        <label><span>政治面貌</span><input v-model="form.political_status" placeholder="共青团员 / 中共党员" /></label>
        <label><span>民族</span><input v-model="form.ethnicity" placeholder="如：汉族" /></label>
        <label><span>籍贯</span><input v-model="form.hometown" placeholder="如：河南郑州" /></label>
        <label><span>现居城市</span><input v-model="form.current_city" placeholder="如：苏州" /></label>
        <label><span>意向城市</span><input v-model="form.target_city" placeholder="如：上海 / 杭州 / 苏州" /></label>
        <label><span>意向岗位</span><input v-model="form.target_position" placeholder="如：AI应用开发" /></label>
        <label><span>内推码</span><input v-model="form.referral_code" placeholder="留空则优先用职位表内推码" /></label>
        <label><span>到岗时间</span><input v-model="form.available_time" placeholder="如：2027-07 / 随时" /></label>
        <label><span>身份证号（仅存本机）</span><input v-model="form.id_card" placeholder="选填，仅存本机" /></label>
        <label>
          <span>默认关联简历（用于同步 PDF）</span>
          <select v-model="form.resume_id">
            <option value="">自动使用最新一份带 PDF 的简历</option>
            <option v-for="r in resumes" :key="r.id" :value="r.id">{{ r.title }}（v{{ r.current_version }}）</option>
          </select>
        </label>
        <label class="wide"><span>GitHub / 个人主页</span><input v-model="form.github" placeholder="https://github.com/..." /></label>
        <label class="wide"><span>兴趣爱好</span><input v-model="form.hobbies" placeholder="如：开源项目、跑步" /></label>
        <label class="wide">
          <span>自我评价</span>
          <textarea v-model="form.self_evaluation" class="textarea" rows="3" placeholder="简短自我评价（选填）" />
        </label>
      </div>

      <div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
        <h4 style="margin:0 0 8px;font-size:14px">常用证件与附件（仅存本机，快速填充时遇到对应上传框自动填入）</h4>
        <div class="form-grid">
          <div v-for="item in assetSlots" :key="item.slot" style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface-soft)">
            <div>
              <div style="font-size:13px;font-weight:500">{{ item.label }}</div>
              <div class="muted" style="font-size:11.5px">
                {{ localAssets[item.slot]?.exists ? `已存（${localAssets[item.slot]?.file_name}）` : `未上传 · 支持${item.hint}` }}
              </div>
            </div>
            <div class="row" style="gap:6px">
              <label class="btn ghost sm" style="margin:0;cursor:pointer">
                {{ localAssets[item.slot]?.exists ? '更换' : '上传' }}
                <input type="file" :accept="item.accept" style="display:none" @change="handleAssetUpload(item.slot, item.label, $event)" />
              </label>
              <button v-if="localAssets[item.slot]?.exists" type="button" class="btn ghost sm" @click="handleAssetDelete(item.slot, item.label)">删除</button>
            </div>
          </div>
        </div>
      </div>

      <div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
        <div class="side-head">
          <h4 style="margin:0;font-size:14px">基本信息补充字段（如年龄、婚姻状况、期望薪资等）</h4>
          <button class="btn sm" @click="addBasicExtraRow">+ 添加字段</button>
        </div>
        <div v-for="(row, idx) in basicExtraRows" :key="idx" class="row" style="margin-top:8px;gap:8px">
          <input v-model="row.key" class="input" style="flex:1" placeholder="字段名（如：年龄）" />
          <input v-model="row.value" class="input" style="flex:2" placeholder="填写内容（如：24）" />
          <button class="btn ghost sm" @click="basicExtraRows.splice(idx, 1)">删除</button>
        </div>
        <div v-if="!basicExtraRows.length" class="muted" style="padding:8px 0;font-size:12px">
          网申表单中属于「基本信息」但不在上方内置栏位的新字段（例如「年龄」），回存时会自动建在这里。
        </div>
      </div>
    </div>

    <!-- 教育经历 -->
    <div v-else-if="activeTab === 'education'" class="card">
      <div class="side-head">
        <h3 class="card-title" style="margin:0">教育经历（按时间倒序，最高学历排第一）</h3>
        <button class="btn primary sm" @click="addEducation">+ 添加教育经历</button>
      </div>
      <div v-if="!education.length" class="muted" style="padding:16px 0">
        暂无教育经历，可点右上角「✨ 从当前简历导入经历」或手动添加。
      </div>
      <div v-for="(ed, idx) in education" :key="ed.id" class="card" style="margin-top:12px;background:var(--surface-soft)">
        <div class="side-head">
          <strong>教育经历 {{ idx + 1 }}</strong>
          <button class="btn ghost sm" @click="education.splice(idx, 1)">删除</button>
        </div>
        <div class="form-grid">
          <label><span>学校名称</span><input v-model="ed.school" placeholder="如：苏州大学" /></label>
          <label><span>学院</span><input v-model="ed.college" placeholder="如：计算机科学与技术学院" /></label>
          <label><span>专业</span><input v-model="ed.major" placeholder="如：软件工程" /></label>
          <label><span>学历</span><input v-model="ed.degree" placeholder="硕士 / 本科 / 博士" /></label>
          <label><span>学历类型</span><input v-model="ed.educationType" placeholder="统招全日制" /></label>
          <label><span>开始时间</span><input v-model="ed.startDate" placeholder="如：2024-09" /></label>
          <label><span>结束时间</span><input v-model="ed.endDate" placeholder="如：2027-06" /></label>
          <label><span>GPA / 成绩</span><input v-model="ed.gpa" placeholder="如：3.8/4.0" /></label>
          <label><span>排名</span><input v-model="ed.ranking" placeholder="如：前 10%" /></label>
          <label class="wide"><span>主修课程</span><input v-model="ed.majorCourses" placeholder="数据结构、操作系统、计算机网络…" /></label>
        </div>
        <div style="margin-top:8px">
          <div v-for="(row, rIdx) in getExtraRows(ed.id)" :key="rIdx" class="row" style="margin-top:6px;gap:8px">
            <input v-model="row.key" class="input" style="flex:1" placeholder="补充字段名（如：研究方向）" />
            <input v-model="row.value" class="input" style="flex:2" placeholder="填写内容" />
            <button class="btn ghost sm" @click="getExtraRows(ed.id).splice(rIdx, 1)">删除</button>
          </div>
          <button class="btn ghost sm" style="margin-top:6px" @click="addItemExtra(ed.id)">+ 补充字段</button>
        </div>
      </div>
    </div>

    <!-- 实习/工作 -->
    <div v-else-if="activeTab === 'experience'" class="card">
      <div class="side-head">
        <h3 class="card-title" style="margin:0">实习 / 工作经历</h3>
        <button class="btn primary sm" @click="addExperience">+ 添加实习经历</button>
      </div>
      <div v-if="!experience.length" class="muted" style="padding:16px 0">
        暂无实习经历，可点右上角「✨ 从当前简历导入经历」或手动添加。
      </div>
      <div v-for="(ex, idx) in experience" :key="ex.id" class="card" style="margin-top:12px;background:var(--surface-soft)">
        <div class="side-head">
          <strong>实习经历 {{ idx + 1 }}</strong>
          <button class="btn ghost sm" @click="experience.splice(idx, 1)">删除</button>
        </div>
        <div class="form-grid">
          <label><span>公司名称</span><input v-model="ex.company" placeholder="公司全称" /></label>
          <label><span>职位</span><input v-model="ex.position" placeholder="如：AI 应用开发实习生" /></label>
          <label><span>开始时间</span><input v-model="ex.startDate" placeholder="如：2026-05" /></label>
          <label><span>结束时间</span><input v-model="ex.endDate" placeholder="如：2026-08 或 至今" /></label>
          <label class="wide">
            <span>工作内容与成果</span>
            <textarea v-model="ex.description" class="textarea" rows="5" placeholder="粘贴该段实习的详细要点" />
          </label>
        </div>
      </div>
    </div>

    <!-- 项目经历 -->
    <div v-else-if="activeTab === 'projects'" class="card">
      <div class="side-head">
        <h3 class="card-title" style="margin:0">项目经历</h3>
        <button class="btn primary sm" @click="addProject">+ 添加项目经历</button>
      </div>
      <div v-if="!projects.length" class="muted" style="padding:16px 0">
        暂无项目经历，可点右上角「✨ 从当前简历导入经历」或手动添加。
      </div>
      <div v-for="(pr, idx) in projects" :key="pr.id" class="card" style="margin-top:12px;background:var(--surface-soft)">
        <div class="side-head">
          <strong>项目经历 {{ idx + 1 }}</strong>
          <button class="btn ghost sm" @click="projects.splice(idx, 1)">删除</button>
        </div>
        <div class="form-grid">
          <label><span>项目名称</span><input v-model="pr.name" placeholder="项目名称" /></label>
          <label><span>担任角色</span><input v-model="pr.role" placeholder="如：核心开发 / 独立开发" /></label>
          <label><span>开始时间</span><input v-model="pr.startDate" placeholder="如：2026-02" /></label>
          <label><span>结束时间</span><input v-model="pr.endDate" placeholder="如：2026-05" /></label>
          <label class="wide">
            <span>项目描述与亮点</span>
            <textarea v-model="pr.description" class="textarea" rows="5" placeholder="粘贴项目背景、架构与量化结果" />
          </label>
        </div>
      </div>
    </div>

    <!-- 技能与奖项 -->
    <div v-else-if="activeTab === 'skills'" class="card">
      <h3 class="card-title">专业技能</h3>
      <div class="row" style="margin-bottom:10px">
        <input v-model="newSkill" class="input" style="flex:1" placeholder="输入技能条目（如：熟悉 Python、FastAPI、LangGraph），回车添加"
               @keydown.enter.prevent="addSkill" />
        <button class="btn primary sm" @click="addSkill">添加技能</button>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:18px">
        <span v-for="(sk, i) in skills" :key="i" class="chip" style="display:inline-flex;align-items:center;gap:6px">
          {{ sk }}
          <button style="border:0;background:none;cursor:pointer;color:inherit;padding:0" @click="skills.splice(i, 1)">×</button>
        </span>
        <span v-if="!skills.length" class="muted">暂无技能条目</span>
      </div>

      <div class="side-head" style="margin-top:16px">
        <h3 class="card-title" style="margin:0">获奖与荣誉</h3>
        <button class="btn sm" @click="addAward">+ 添加奖项</button>
      </div>
      <div v-for="(aw, idx) in awards" :key="aw.id" class="card" style="margin-top:10px;background:var(--surface-soft)">
        <div class="side-head">
          <strong>奖项 {{ idx + 1 }}</strong>
          <button class="btn ghost sm" @click="awards.splice(idx, 1)">删除</button>
        </div>
        <div class="form-grid">
          <label><span>奖项名称</span><input v-model="aw.name" placeholder="如：研究生一等奖学金" /></label>
          <label><span>角色 / 级别</span><input v-model="aw.role" placeholder="如：一作 / 国家级" /></label>
          <label><span>获奖时间</span><input v-model="aw.date" placeholder="如：2025-10" /></label>
          <label class="wide"><span>说明</span><input v-model="aw.description" placeholder="简短补充说明" /></label>
        </div>
      </div>

      <div class="side-head" style="margin-top:16px">
        <h3 class="card-title" style="margin:0">证书 / 英语水平</h3>
        <button class="btn sm" @click="addCert">+ 添加证书</button>
      </div>
      <div v-for="(ct, idx) in certifications" :key="ct.id" class="card" style="margin-top:10px;background:var(--surface-soft)">
        <div class="side-head">
          <strong>证书 {{ idx + 1 }}</strong>
          <button class="btn ghost sm" @click="certifications.splice(idx, 1)">删除</button>
        </div>
        <div class="form-grid">
          <label><span>证书名称</span><input v-model="ct.name" placeholder="如：CET-6" /></label>
          <label><span>颁发机构</span><input v-model="ct.issuer" placeholder="如：教育部考试中心" /></label>
          <label><span>获得时间</span><input v-model="ct.date" placeholder="如：2023-06" /></label>
          <label><span>证书编号</span><input v-model="ct.credentialId" placeholder="选填" /></label>
        </div>
      </div>
    </div>

    <!-- 动态自定义大项（如语言能力 / 论文发表 / 校园经历） -->
    <div v-else-if="activeCustomSection" class="card">
      <div class="side-head">
        <div class="row" style="gap:8px;align-items:center">
          <input v-model="activeCustomSection.title" class="input" style="font-weight:600;width:200px" placeholder="大项名称" />
          <span class="muted">共 {{ activeCustomSection.items.length }} 项（自动回填同名网申大项）</span>
        </div>
        <div class="row" style="gap:8px">
          <button class="btn primary sm" @click="addSectionItem(activeCustomSection)">+ 添加条目</button>
          <button class="btn ghost sm" @click="removeCustomSection(activeCustomSection.id)">删除此大项</button>
        </div>
      </div>
      <div v-if="!activeCustomSection.items.length" class="muted" style="padding:16px 0">
        暂无条目，可点击右上角「+ 添加条目」。
      </div>
      <div v-for="(it, idx) in activeCustomSection.items" :key="it.id" class="card" style="margin-top:12px;background:var(--surface-soft)">
        <div class="side-head">
          <div class="row" style="gap:8px;align-items:center">
            <strong>条目 {{ idx + 1 }}</strong>
            <input v-model="it.title" class="input" style="width:200px" placeholder="条目标题（如：英语）" />
          </div>
          <div class="row" style="gap:6px">
            <button class="btn sm" @click="addSectionField(it)">+ 添加字段</button>
            <button class="btn ghost sm" @click="activeCustomSection.items.splice(idx, 1)">删除</button>
          </div>
        </div>
        <div v-for="(row, rIdx) in it.fieldRows" :key="rIdx" class="row" style="margin-top:8px;gap:8px">
          <input v-model="row.key" class="input" style="flex:1" placeholder="字段名（如：精通程度）" />
          <input v-model="row.value" class="input" style="flex:2" placeholder="填写内容（如：日常会话）" />
          <button class="btn ghost sm" @click="it.fieldRows.splice(rIdx, 1)">删除</button>
        </div>
      </div>
    </div>
  </div>
</template>
