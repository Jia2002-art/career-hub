export interface MatchHit {
  kind: 'job_track' | 'tech' | 'company' | 'season' | 'content_type' | 'keyword' | string
  kind_label: string
  label: string
  weight: number
}

export interface PostMatch {
  matched: boolean
  score: number
  percent: number
  level: string
  hits: MatchHit[]
}

export interface Post {
  fingerprint: string
  note_id: string
  title: string
  content: string
  content_format?: string
  content_preview?: string
  content_markdown?: string
  content_html?: string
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
  ocr?: Array<{ image_url: string; text: string; engine: string; created_at: string }>
  match?: PostMatch | null
}

export interface UserProfile {
  target_roles: string[]
  tech_stack: string[]
  companies: string[]
  seasons: string[]
  content_types: string[]
  keywords: string[]
  updated_at?: string
}

export interface ProfileOption {
  value: string
  count: number
}

export interface ProfileOptions {
  target_roles: ProfileOption[]
  tech_stack: ProfileOption[]
  companies: ProfileOption[]
  content_types: ProfileOption[]
  seasons: ProfileOption[]
}

export interface ProfileSuggestions {
  favorites_count: number
  target_roles: ProfileOption[]
  tech_stack: ProfileOption[]
  companies: ProfileOption[]
  seasons: ProfileOption[]
  content_types: ProfileOption[]
  keywords: ProfileOption[]
}

export interface ProfileResponse {
  profile: UserProfile
  is_empty: boolean
  matched_posts?: number
  suggestions?: ProfileSuggestions
  options?: ProfileOptions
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
  with_ocr?: number
  ocr_images?: number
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
  source?: 'text' | 'pdf' | string
  has_file?: boolean
  file_name?: string
  file_size?: number
  file_pages?: number
  ocr_used?: boolean
}

export interface Resume {
  id: string
  title: string
  target_role: string
  current_version: number
  created_at: string
  updated_at: string
  current_file_name?: string
  versions?: ResumeVersion[]
}

export interface ResumeUploadExtracted {
  filename: string
  pages: number
  chars: number
  ocr_used: boolean
  ocr_pages: number
  size: number
  elapsed: number
}

export interface ResumeUploadResult {
  resume: Resume
  extracted: ResumeUploadExtracted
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

export interface ApplicationEvent {
  id: string
  stage: string
  result: 'passed' | 'failed' | 'invited'
  happened_at: string
  note: string
}

export interface ApplicationProposal {
  action: 'advance' | 'fail' | 'invite' | '' | string
  stage: string
  label: string
  possible: boolean
  reason: string
  text: string
  will_create?: boolean
  matched: null | {
    id: string
    company: string
    position: string
    applied_at: string
    stage_text: string
    highest_stage: string
    highest_stage_label: string
    invited_stage?: string
    invited_label?: string
    status_label: string
    outcome: string
  }
}

export interface ApplicationRecord {
  id: string
  company: string
  position: string
  channel: string
  applied_at: string
  resume_id: string
  resume_version: number | null
  resume_title?: string
  resume_label: string
  outcome: '' | 'offer' | 'rejected' | 'withdrawn' | string
  outcome_label: string
  status_label: string
  highest_stage: string
  highest_stage_label: string
  invited_stage?: string
  invited_label?: string
  next_stage: string
  next_stage_label: string
  failed_stage: string
  failed_stage_label: string
  stage_text: string
  last_activity: string
  days_since_last: number
  stale: boolean
  note: string
  url: string
  source: string
  needs_review: boolean
  kind?: 'new' | 'update' | string
  signal_action?: string
  signal_stage?: string
  signal_label?: string
  proposal?: ApplicationProposal | null
  ocr_text?: string
  created_at: string
  updated_at: string
  events: ApplicationEvent[]
}

export interface ApplicationSuggestion {
  level: 'high' | 'mid' | 'info' | string
  kind: string
  title: string
  detail: string
  actions: string[]
}

export interface FunnelRow {
  stage: string
  label: string
  reached: number
  from_prev: number
  from_start: number
}

export interface VersionStat {
  resume_id: string
  resume_title: string
  resume_target_role: string
  version: number | null
  label: string
  version_note: string
  is_current: boolean
  applications: number
  screening_passed: number
  screening_rate: number
  interview_reached: number
  interview_rate: number
  offer: number
  rejected: number
  active: number
  withdrawn: number
  latest_applied_at: string
}

export interface ChannelStat {
  channel: string
  applications: number
  screening_passed: number
  screening_rate: number
  interview_reached: number
  offer: number
}

export interface MonthStat {
  month: string
  applications: number
  screening_passed: number
  interview_reached: number
  offer: number
}

export interface CompanyStat {
  company: string
  applications: number
  screening_passed: number
  interview_reached: number
  offer: number
}

export interface ApplicationStats {
  totals: {
    applications: number
    active: number
    offer: number
    rejected: number
    withdrawn: number
    drafts: number
    screening_passed: number
    interview_reached: number
    stale: number
  }
  funnel: FunnelRow[]
  bottleneck: {
    found: boolean
    from_stage?: string
    from_label?: string
    to_stage?: string
    to_label?: string
    reached_before?: number
    reached_after?: number
    dropped?: number
    drop_rate?: number
  }
  by_version: VersionStat[]
  by_channel: ChannelStat[]
  by_month: MonthStat[]
  by_company: CompanyStat[]
  suggestions: ApplicationSuggestion[]
  stages: Array<{ key: string; label: string }>
  channels: string[]
}

export interface ApplicationResumeOption {
  id: string
  title: string
  target_role: string
  current_version: number
  versions: Array<{ version: number; note: string; created_at: string }>
}

export interface ApplicationOptions {
  resumes: ApplicationResumeOption[]
  companies: string[]
  channels: string[]
  stages: Array<{ key: string; label: string }>
  outcomes: Array<{ key: string; label: string }>
}

export interface ChatProviderInfo {
  label: string
  base_url: string
  model: string
  docs: string
}

export interface ChatConfig {
  provider: string
  base_url: string
  model: string
  has_api_key: boolean
  api_key_mask: string
  temperature: number
  timeout: number
  ready: boolean
  source: string
  providers: Record<string, ChatProviderInfo>
}

export interface ChatSession {
  id: string
  title: string
  created_at: string
  updated_at: string
  last_message?: string
}

export interface ChatPending {
  tool: string
  arguments: Record<string, unknown>
  action: string
  preview: Record<string, unknown>
  hint: string
  message_id?: number
}

export interface ChatCard {
  kind: 'post' | 'pdf'
  fingerprint?: string
  title: string
  content_type?: string
  companies?: string[]
  tech_stack?: string[]
  url?: string
  percent?: number
  resume_id?: string
  version?: number
  pages?: number
  size?: number
  view_url?: string
  download_url?: string
}

export interface ChatMessage {
  id: number
  session_id: string
  role: 'user' | 'assistant' | 'tool' | 'system_note'
  content: string
  content_html?: string
  tool_name: string
  tool_args: Record<string, unknown> | null
  tool_result: unknown
  pending: ChatPending | null
  cards?: ChatCard[]
  status: string
  created_at: string
}

export interface ChatResult {
  reply: string
  content_html: string
  pending: ChatPending | null
  cards?: ChatCard[]
  error?: string
  events?: Array<{ kind: string; data: Record<string, unknown> }>
}

export interface JobSource {
  id: string
  name: string
  url: string
  kind: string
  enabled: boolean
  field_map: Record<string, string>
  last_fetched_at: string | null
  last_status: string
  last_error: string
  created_at: string
  updated_at: string
}

export interface JobItem {
  id: string
  source_id: string
  source_name: string
  fingerprint: string
  company: string
  company_norm: string
  position: string
  url: string
  location: string
  industry: string
  job_type: string
  referral_code: string
  note: string
  source_updated_at: string
  discovered_at: string
  registered_at: string | null
  application_id: string | null
  match_score?: number
  match_reasons?: string[]
}

export interface JobRecommendations {
  items: JobItem[]
  total: number
  facets?: {
    locations: string[]
    industries: string[]
    job_types: string[]
    sources: Array<{ id: string; name: string; count: number }>
  }
  stats: {
    total_collected: number
    blocked_companies: number
    dedup_applied: number
    dedup_blocked: number
  }
}

export interface BlockedCompany {
  company_norm: string
  company: string
  reason: string
  created_at: string
}

export interface JobApplyAssist {
  job: JobItem
  url: string
  resume: { id: string; title: string; version: number | null; label: string } | null
  clipboard: string
  checklist: string[]
  autofill_ready?: boolean
}

export interface AutofillProfileField {
  key: string
  label: string
  placeholder: string
  group: string
}

export interface EducationItem {
  id: string
  school: string
  college: string
  educationType: string
  major: string
  degree: string
  startDate: string
  endDate: string
  gpa: string
  ranking: string
  majorCourses: string
}

export interface ExperienceItem {
  id: string
  company: string
  position: string
  startDate: string
  endDate: string
  description: string
}

export interface ProjectItem {
  id: string
  name: string
  role: string
  startDate: string
  endDate: string
  description: string
}

export interface AwardItem {
  id: string
  name: string
  role: string
  date: string
  description: string
}

export interface CertificationItem {
  id: string
  name: string
  issuer: string
  date: string
  credentialId: string
}

export interface CustomSectionItem {
  id: string
  title: string
  fields: Record<string, string>
}

export interface CustomSection {
  id: string
  title: string
  items: CustomSectionItem[]
}

export interface AutofillProfile {
  name: string
  gender: string
  phone: string
  email: string
  birthday: string
  political_status: string
  wechat?: string
  ethnicity?: string
  hometown?: string
  id_card?: string
  school: string
  major: string
  degree: string
  graduation_year: string
  target_city: string
  current_city: string
  target_position: string
  referral_code: string
  available_time: string
  github: string
  self_evaluation?: string
  hobbies?: string
  resume_id: string
  basic_extra_fields?: Record<string, string>
  custom_fields: Record<string, string>
  custom_sections?: CustomSection[]
  education?: EducationItem[]
  experience?: ExperienceItem[]
  projects?: ProjectItem[]
  awards?: AwardItem[]
  certifications?: CertificationItem[]
  skills?: string[]
}

export type LocalAssetSlot = 'id_card_front' | 'id_card_back' | 'photo' | 'transcript' | 'enrollment_report'

export interface AutofillProfileResponse {
  profile: AutofillProfile
  fields: AutofillProfileField[]
  ready: boolean
  local_assets?: Partial<Record<LocalAssetSlot, { exists: boolean; file_name: string }>>
}

export interface AutofillEntry {
  field: string
  label: string
  value: string
  status: 'filled' | 'failed' | string
  message: string
}

export interface AutofillResult {
  job_id: string
  company: string
  position: string
  url: string
  title: string
  entries: AutofillEntry[]
  manual: string[]
  filled: number
  failed: number
  skipped: number
  controls?: number
  resume_file: string
}

export interface PostsSchedule {
  enabled: boolean
  interval_minutes: number
  queries: string[]
  max_details: number
  max_requests: number
  delay: number
  no_tag: boolean
  last_run_at: string
  last_status: string
  last_summary: string
  next_run_at: string
  running: boolean
}

export interface JobsSchedule {
  enabled: boolean
  interval_minutes: number
  sync_docs: boolean
  last_run_at: string
  last_status: string
  last_summary: string
  next_run_at: string
  running: boolean
}

export interface SchedulesState {
  posts: PostsSchedule
  jobs: JobsSchedule
}
