import type {
  BuildResumeResult, DiagnosisReport, Post, Resume, Snippet, Stats, StyleList, VersionDiff,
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
  snippets: () => request<Snippet[]>('/api/snippets'),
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
}
