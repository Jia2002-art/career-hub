export interface Post {
  fingerprint: string
  note_id: string
  title: string
  content: string
  content_preview?: string
  url: string
  author: string
  liked_count: number
  source_keyword: string
  publish_time: string
  image_count: number
  images: string[]
  source_file: string
  content_type: string
  job_tracks: string[]
  tech_stack: string[]
  companies: string[]
  seasons: string[]
  needs_ocr: boolean
  quality_flags: string[]
}

export interface Stats {
  posts: number
  snippets: number
  content_type: Record<string, number>
  job_tracks: Record<string, number>
  tech_stack: Record<string, number>
  companies: Record<string, number>
  seasons: Record<string, number>
  season_groups: Record<string, number>
  favorites: number
  with_images: number
  needs_ocr: number
  recent_imports: Array<Record<string, unknown>>
}

export interface Snippet {
  snippet_id: string
  post_id: string
  post_title: string
  kind: string
  text: string
  tech_stack: string[]
  metrics: string[]
  source_url: string
  author: string
}

export interface ResumeVersion {
  version: number
  content: string
  note: string
  created_at: string
}

export interface Resume {
  id: string
  title: string
  target_role: string
  current_version: number
  created_at: string
  updated_at: string
  versions?: ResumeVersion[]
}

export interface DiffLine {
  type: 'equal' | 'add' | 'del'
  text: string
}

export interface VersionDiff {
  resume_id: string
  v1: number
  v2: number
  lines: DiffLine[]
  added: number
  deleted: number
}

export interface DiagnosticReference {
  title: string
  text: string
  metrics: string[]
  tech_stack: string[]
  source_url: string
  match_score: number
}

export interface DiagnosticIssue {
  rule_id: string
  title: string
  severity: '高' | '中' | '低'
  evidence: string
  suggestion: string
  reference: DiagnosticReference | null
}

export interface DiagnosisReport {
  score: number
  score_note: string
  summary: {
    chars: number
    entries: number
    quantified_entries: number
    quantified_ratio: number
    tech_stack: string[]
    matched_track: string
    issue_count: number
    by_severity: Record<string, number>
  }
  issues: DiagnosticIssue[]
  method: string
}

export interface StyleExample {
  title: string
  text: string
  metrics: string[]
  tech_stack: string[]
  source_url: string
}

export interface ResumeStyle {
  id: string
  name: string
  tagline: string
  suitable_for: string[]
  writing_rules: string[]
  drop_sections: string[]
  max_bullet_chars: number
  max_bullets_per_section: number
  bullet_mode: string
  example: StyleExample | null
}

export interface StyleList {
  styles: ResumeStyle[]
  rules: Record<string, string>
  disclaimer: string
}

export interface BuildChange {
  rule: string
  rule_name: string
  section: string
  before: string
  after: string
  reason: string
}

export interface BuildPending {
  section: string
  kind: string
  text: string
  reason: string
}

export interface BuildResumeResult {
  style: ResumeStyle
  target_role: string
  recommended_style: string
  markdown: string
  stats: {
    chars_in: number
    chars_out: number
    sections: number
    bullets: number
    rewritten_bullets: number
    dropped_sections: string[]
    changes: number
    pending: number
  }
  changes: BuildChange[]
  pending: BuildPending[]
  sections: Array<{ title: string; bullets: number; lines: number }>
  disclaimer: string
}
