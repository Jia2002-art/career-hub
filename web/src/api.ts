import type {
  ApplicationOptions, ApplicationRecord, ApplicationStats, AutofillProfileResponse, AutofillResult,
  BlockedCompany, BuildResumeResult, ChatConfig, ChatMessage, ChatResult, ChatSession, DiagnosisReport,
  JobApplyAssist, JobItem, JobRecommendations, JobSource, JobsSchedule, Post, PostsSchedule,
  ProfileResponse, Resume, ResumeUploadResult, SchedulesState, Snippet, Stats, StyleList, UserProfile,
  VersionDiff,
} from './types'

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`
    try {
      const data = await resp.json()
      msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data)
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  return resp.json() as Promise<T>
}

export type ChatStreamHandler = (kind: string, data: Record<string, any>) => void

/** 解析后端 SSE 事件流（delta / tool_start / tool_end / reply / pending / error / done） */
async function streamRequest(
  url: string,
  body: Record<string, unknown>,
  onEvent: ChatStreamHandler,
  signal?: AbortSignal,
): Promise<void> {
  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!resp.ok || !resp.body) {
    let msg = `请求失败 (${resp.status})`
    try {
      const data = await resp.json()
      msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data)
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let idx = buf.indexOf('\n\n')
    while (idx !== -1) {
      const block = buf.slice(0, idx)
      buf = buf.slice(idx + 2)
      let kind = 'message'
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) kind = line.slice(6).trim()
        else if (line.startsWith('data:')) {
          const raw = line.slice(5).trim()
          if (raw) {
            try { onEvent(kind, JSON.parse(raw)) } catch { /* ignore malformed chunk */ }
          }
        }
      }
      idx = buf.indexOf('\n\n')
    }
  }
}

export const api = {
  stats: () => request<Stats>('/api/stats'),
  posts: (params: Record<string, string | number | boolean>) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== '' && v !== undefined && v !== null) qs.set(k, String(v))
    })
    return request<{ total: number; items: Post[] }>(`/api/posts?${qs}`)
  },
  postDetail: (fingerprint: string) =>
    request<Post>(`/api/posts/${encodeURIComponent(fingerprint)}`),
  runOcr: (fingerprint: string) =>
    request<{ result: Record<string, unknown>; ocr: NonNullable<Post['ocr']> }>(
      `/api/posts/${encodeURIComponent(fingerprint)}/ocr`, { method: 'POST' },
    ),
  snippets: () => request<Snippet[]>('/api/snippets'),
  getProfile: () => request<ProfileResponse>('/api/profile'),
  saveProfile: (body: UserProfile) =>
    request<ProfileResponse>('/api/profile', { method: 'PUT', body: JSON.stringify(body) }),
  favorites: () => request<{ fingerprints: string[] }>('/api/favorites'),
  addFavorite: (fp: string) =>
    request<{ favorited: boolean }>(`/api/favorites/${encodeURIComponent(fp)}`, { method: 'POST' }),
  removeFavorite: (fp: string) =>
    request<{ favorited: boolean }>(`/api/favorites/${encodeURIComponent(fp)}`, { method: 'DELETE' }),
  nowcoder: (body: {
    query: string
    pages: number
    max_details: number
    max_requests: number
    delay: number
    no_tag: boolean
  }) => request<Record<string, unknown>>('/api/nowcoder', { method: 'POST', body: JSON.stringify(body) }),
  importPaths: (paths: string[]) =>
    request<Record<string, unknown>>('/api/import', { method: 'POST', body: JSON.stringify({ paths }) }),
  refreshImages: () => request<Record<string, unknown>>('/api/refresh-images', { method: 'POST' }),

  listResumes: () => request<Resume[]>('/api/resumes'),
  createResume: (body: { title: string; content: string; target_role: string; note?: string }) =>
    request<Resume>('/api/resumes', { method: 'POST', body: JSON.stringify(body) }),
  getResume: (id: string) => request<Resume>(`/api/resumes/${id}`),
  saveVersion: (id: string, body: Record<string, unknown>) =>
    request<Resume>(`/api/resumes/${id}/versions`, { method: 'POST', body: JSON.stringify(body) }),
  rollback: (id: string, version: number, note = '') =>
    request<Resume>(`/api/resumes/${id}/rollback`, {
      method: 'POST',
      body: JSON.stringify({ version, note }),
    }),
  compare: (id: string, v1: number, v2: number) =>
    request<VersionDiff>(`/api/resumes/${id}/compare?v1=${v1}&v2=${v2}`),
  deleteResume: (id: string) =>
    request<{ deleted: boolean }>(`/api/resumes/${id}`, { method: 'DELETE' }),
  // 上传 PDF：原始请求体直传（application/pdf），文件名/标题等走查询参数
  uploadResume: (
    file: File,
    opts: { filename?: string; title?: string; target_role?: string; note?: string } = {},
  ) => {
    const qs = new URLSearchParams()
    Object.entries({ filename: file.name, ...opts }).forEach(([k, v]) => {
      if (v) qs.set(k, String(v))
    })
    return request<ResumeUploadResult>(`/api/resumes/upload?${qs}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: file,
    })
  },
  uploadResumeVersion: (id: string, file: File, opts: { filename?: string; note?: string } = {}) => {
    const qs = new URLSearchParams()
    Object.entries({ filename: file.name, ...opts }).forEach(([k, v]) => {
      if (v) qs.set(k, String(v))
    })
    return request<ResumeUploadResult>(`/api/resumes/${id}/versions/pdf?${qs}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: file,
    })
  },
  resumeVersionFileUrl: (id: string, version: number, download = false) =>
    `/api/resumes/${id}/versions/${version}/file${download ? '?download=1' : ''}`,
  exportResumeVersionPdf: (id: string, version: number, body: { attach?: boolean; include_photo?: boolean } = {}) =>
    request<{
      resume_id: string; version: number; file_name: string; size: number; pages: number;
      engine: string; attached: boolean; view_url: string; download_url: string;
    }>(`/api/resumes/${encodeURIComponent(id)}/versions/${version}/export-pdf`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  exportDraftPdf: async (body: { content: string; title?: string; target_role?: string; include_photo?: boolean }) => {
    const resp = await fetch('/api/resumes/export-pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    if (!resp.ok) {
      let msg = `导出 PDF 失败 (${resp.status})`
      try {
        const data = await resp.json()
        msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data)
      } catch { /* ignore */ }
      throw new Error(msg)
    }
    return resp.blob()
  },

  diagnose: (body: {
    content?: string | null
    resume_id?: string | null
    version?: number | null
    target_role?: string
  }) => request<DiagnosisReport>('/api/diagnose', { method: 'POST', body: JSON.stringify(body) }),

  resumeStyles: () => request<StyleList>('/api/resume-styles'),
  generateResume: (body: {
    content?: string | null
    resume_id?: string | null
    version?: number | null
    style_id: string
    target_role?: string
  }) => request<BuildResumeResult>('/api/resumes/generate', { method: 'POST', body: JSON.stringify(body) }),
  // ---- 投递追踪 ----
  applications: (params: { status?: string; q?: string } = {}) => {
    const qs = new URLSearchParams()
    if (params.status) qs.set('status', params.status)
    if (params.q) qs.set('q', params.q)
    return request<{ total: number; items: ApplicationRecord[]; drafts: ApplicationRecord[] }>(
      `/api/applications?${qs}`,
    )
  },
  applicationDrafts: () =>
    request<{ total: number; items: ApplicationRecord[] }>('/api/applications/drafts'),
  applicationStats: () => request<ApplicationStats>('/api/applications/stats'),
  applicationOptions: () => request<ApplicationOptions>('/api/applications/options'),
  createApplication: (body: Record<string, unknown>) =>
    request<ApplicationRecord>('/api/applications', { method: 'POST', body: JSON.stringify(body) }),
  updateApplication: (id: string, body: Record<string, unknown>) =>
    request<ApplicationRecord>(`/api/applications/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  advanceApplication: (id: string, body: { stage?: string; date?: string; note?: string } = {}) =>
    request<ApplicationRecord>(`/api/applications/${id}/advance`, { method: 'POST', body: JSON.stringify(body) }),
  failApplication: (id: string, body: { date?: string; note?: string } = {}) =>
    request<ApplicationRecord>(`/api/applications/${id}/fail`, { method: 'POST', body: JSON.stringify(body) }),
  confirmApplication: (id: string) =>
    request<ApplicationRecord>(`/api/applications/${id}/confirm`, { method: 'POST' }),
  deleteApplication: (id: string) =>
    request<{ deleted: boolean }>(`/api/applications/${id}`, { method: 'DELETE' }),
  captureApplication: (text = '') =>
    request<{ draft: ApplicationRecord; duplicate: ApplicationRecord | null; extracted: Record<string, unknown> }>(
      '/api/applications/capture', { method: 'POST', body: JSON.stringify(text ? { text } : {}) },
    ),
  applicationRelatedPosts: (id: string) =>
    request<{
      company: string
      total: number
      items: Array<{
        post_id: string
        title: string
        company: string
        content_type: string
        tech_stack: string[]
        url: string
        created_at: string
        excerpt: string
      }>
    }>(`/api/applications/${encodeURIComponent(id)}/related-posts`),
  importApplications: (csv_text: string) =>
    request<{ imported: number; skipped: number; errors: string[] }>('/api/applications/import', {
      method: 'POST', body: JSON.stringify({ csv_text }),
    }),
  // ---- 对话 Agent ----
  chatConfig: () => request<ChatConfig>('/api/chat/config'),
  saveChatConfig: (body: Record<string, unknown>) =>
    request<ChatConfig>('/api/chat/config', { method: 'PUT', body: JSON.stringify(body) }),
  chatTools: () => request<{ tools: Array<{ name: string; description: string; write: boolean }> }>('/api/chat/tools'),
  chatSessions: () => request<{ items: ChatSession[] }>('/api/chat/sessions'),
  createChatSession: () => request<ChatSession>('/api/chat/sessions', { method: 'POST' }),
  getChatSession: (id: string) =>
    request<{ session: ChatSession; messages: ChatMessage[] }>(`/api/chat/sessions/${encodeURIComponent(id)}`),
  deleteChatSession: (id: string) =>
    request<{ deleted: boolean }>(`/api/chat/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  renameChatSession: (id: string, title: string) =>
    request<ChatSession>(`/api/chat/sessions/${encodeURIComponent(id)}`, {
      method: 'PATCH', body: JSON.stringify({ title }),
    }),
  sendChat: (id: string, message: string) =>
    request<ChatResult>(`/api/chat/sessions/${encodeURIComponent(id)}/send`, {
      method: 'POST', body: JSON.stringify({ message }),
    }),
  confirmChat: (id: string, approved: boolean) =>
    request<ChatResult>(`/api/chat/sessions/${encodeURIComponent(id)}/confirm`, {
      method: 'POST', body: JSON.stringify({ approved }),
    }),
  streamChat: (id: string, message: string, onEvent: ChatStreamHandler, signal?: AbortSignal) =>
    streamRequest(`/api/chat/sessions/${encodeURIComponent(id)}/stream`, { message }, onEvent, signal),
  streamConfirm: (id: string, approved: boolean, onEvent: ChatStreamHandler, signal?: AbortSignal) =>
    streamRequest(`/api/chat/sessions/${encodeURIComponent(id)}/confirm/stream`, { approved }, onEvent, signal),
  // ---- 职位推荐 ----
  jobSources: () => request<{ items: JobSource[] }>('/api/jobs/sources'),
  addJobSource: (body: Record<string, unknown>) =>
    request<JobSource>('/api/jobs/sources', { method: 'POST', body: JSON.stringify(body) }),
  updateJobSource: (id: string, body: Record<string, unknown>) =>
    request<JobSource>(`/api/jobs/sources/${encodeURIComponent(id)}`, {
      method: 'PUT', body: JSON.stringify(body),
    }),
  deleteJobSource: (id: string) =>
    request<{ deleted: boolean }>(`/api/jobs/sources/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  fetchJobSource: (id: string) =>
    request<Record<string, unknown>>(`/api/jobs/sources/${encodeURIComponent(id)}/fetch`, { method: 'POST' }),
  fetchAllJobSources: () =>
    request<{ items: Array<Record<string, unknown>> }>('/api/jobs/fetch-all', { method: 'POST' }),
  syncDocsJobs: (url: string) =>
    request<{ source: string; status: string; total: number; added: number; duplicate: number;
      blocked: number; dedup_applied: number; invalid: number }>('/api/jobs/sync', {
      method: 'POST', body: JSON.stringify({ url }),
    }),
  jobRecommendations: (params: string | Record<string, string | number | boolean> = '') => {
    const qs = new URLSearchParams()
    if (typeof params === 'string') {
      if (params) qs.set('q', params)
    } else {
      Object.entries(params).forEach(([k, v]) => {
        if (v !== '' && v !== false && v !== undefined && v !== null) qs.set(k, String(v))
      })
    }
    return request<JobRecommendations>(`/api/jobs/recommendations?${qs.toString()}`)
  },
  blockedCompanies: () => request<{ items: BlockedCompany[] }>('/api/jobs/blocked'),
  blockCompany: (company: string, reason = '不感兴趣') =>
    request<{ company: string }>('/api/jobs/block', {
      method: 'POST', body: JSON.stringify({ company, reason }),
    }),
  unblockCompany: (companyNorm: string) =>
    request<{ deleted: boolean }>(`/api/jobs/block/${encodeURIComponent(companyNorm)}`, { method: 'DELETE' }),
  jobApplyAssist: (id: string, resumeId = '') =>
    request<JobApplyAssist>(
      `/api/jobs/${encodeURIComponent(id)}/apply-assist?resume_id=${encodeURIComponent(resumeId)}`,
    ),
  openJobInBrowser: (id: string) =>
    request<{ job_id: string; company: string; position: string; url: string; title: string; pages: number }>(
      `/api/jobs/${encodeURIComponent(id)}/open-browser`, { method: 'POST' },
    ),
  jobBrowserStatus: () =>
    request<{ running: boolean; pages: Array<{ url: string; title: string }> }>('/api/jobs/browser/status'),
  closeJobBrowser: () =>
    request<{ closed: boolean }>('/api/jobs/browser/close', { method: 'POST' }),
  autofillProfile: () =>
    request<AutofillProfileResponse>('/api/jobs/autofill-profile'),
  saveAutofillProfile: (body: Record<string, unknown>) =>
    request<AutofillProfileResponse>('/api/jobs/autofill-profile', {
      method: 'PUT', body: JSON.stringify(body),
    }),
  uploadLocalAsset: async (slot: string, file: File) => {
    const data_url = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result || ''))
      reader.onerror = () => reject(new Error('读取文件失败'))
      reader.readAsDataURL(file)
    })
    return request<{ ok: boolean; local_assets: AutofillProfileResponse['local_assets'] }>(
      `/api/jobs/autofill-profile/asset/${encodeURIComponent(slot)}`,
      { method: 'POST', body: JSON.stringify({ file_name: file.name, data_url }) },
    )
  },
  deleteLocalAsset: (slot: string) =>
    request<{ ok: boolean; local_assets: AutofillProfileResponse['local_assets'] }>(
      `/api/jobs/autofill-profile/asset/${encodeURIComponent(slot)}`, { method: 'DELETE' },
    ),
  importResumeToAutofill: (resumeId = '') =>
    request<{
      resume_title: string
      education: Record<string, string>[]
      experience: Record<string, string>[]
      projects: Record<string, string>[]
      skills: string[]
    }>('/api/jobs/autofill-profile/import-resume', {
      method: 'POST', body: JSON.stringify({ resume_id: resumeId }),
    }),
  autofillJob: (id: string) =>
    request<AutofillResult>(`/api/jobs/${encodeURIComponent(id)}/autofill`, { method: 'POST' }),
  registerJobApplication: (id: string, body: Record<string, unknown> = {}) =>
    request<{ application: ApplicationRecord }>(`/api/jobs/${encodeURIComponent(id)}/register`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  // ---- 定时更新 ----
  getSchedules: () => request<SchedulesState>('/api/schedules'),
  updatePostsSchedule: (body: Partial<PostsSchedule>) =>
    request<PostsSchedule>('/api/schedules/posts', { method: 'PUT', body: JSON.stringify(body) }),
  updateJobsSchedule: (body: Partial<JobsSchedule>) =>
    request<JobsSchedule>('/api/schedules/jobs', { method: 'PUT', body: JSON.stringify(body) }),
  runScheduleNow: (task: 'posts' | 'jobs') =>
    request<PostsSchedule | JobsSchedule>(`/api/schedules/${task}/run`, { method: 'POST' }),
}
