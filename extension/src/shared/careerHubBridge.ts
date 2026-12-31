import { StorageService, normalizeUserProfile } from './storage';
import { LLMProvider, type LLMConfig } from '../services/llm/types';
import type { UserProfile } from './types';

export const CAREER_HUB_BASE = 'http://127.0.0.1:8000';

export interface CareerHubResumeOption {
  id: string;
  title: string;
  target_role: string;
  current_version: number;
  has_pdf: boolean;
}

export interface AppliedMatch {
  id: string;
  company: string;
  position: string;
  stage: string;
  stage_label: string;
  outcome: string;
  applied_at: string;
}

export interface CareerHubSyncResult {
  resumeTitle: string;
  activeResumeId: string;
  resumes: CareerHubResumeOption[];
  hasPdf: boolean;
  llmSynced: boolean;
  llmModel: string;
  educationCount: number;
  experienceCount: number;
  projectCount: number;
}

const VALID_PROVIDERS = new Set<string>(Object.values(LLMProvider));

function mapProvider(raw: string): LLMProvider {
  const low = (raw || '').trim().toLowerCase();
  if (VALID_PROVIDERS.has(low)) return low as LLMProvider;
  return LLMProvider.CUSTOM;
}

export function openCareerHubTab(tab: 'autofill' | 'apps' | 'chat' | 'resumes' = 'autofill'): void {
  chrome.tabs.create({ url: `${CAREER_HUB_BASE}/?tab=${tab}` }).catch(() => undefined);
}

/**
 * 从本机 Career Hub 同步：
 * 1. 结构化求职资料（基本信息 / 教育 / 实习 / 项目 / 技能 / 奖项 / 自定义字段）
 * 2. 最新简历 PDF（Base64）
 * 3. Career Hub 已配置的 LLM API（供 AI 扫描填充与 AI 框选补填直接使用）
 */
export async function syncFromCareerHub(resumeId = ''): Promise<CareerHubSyncResult> {
  const qs = resumeId ? `?resume_id=${encodeURIComponent(resumeId)}` : '';
  const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/jah-sync${qs}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!resp.ok) {
    throw new Error(`连接本机 Career Hub 失败 (${resp.status})，请确认 python run.py tray 正在运行`);
  }
  const payload = await resp.json();
  if (!payload?.ok || !payload?.profile) {
    throw new Error('Career Hub 返回数据格式异常');
  }

  const incoming = normalizeUserProfile(payload.profile);
  const saved = await StorageService.saveUserProfile(incoming);
  if (!saved) {
    throw new Error('保存到扩展本地存储失败');
  }

  let llmSynced = false;
  let llmModel = '';
  if (payload.llm && payload.llm.apiKey && payload.llm.model) {
    const llmCfg: LLMConfig = {
      provider: mapProvider(String(payload.llm.provider || 'custom')),
      apiKey: String(payload.llm.apiKey),
      baseUrl: String(payload.llm.baseUrl || ''),
      model: String(payload.llm.model),
      temperature: typeof payload.llm.temperature === 'number' ? payload.llm.temperature : 0.2,
    };
    await StorageService.saveLLMConfig(llmCfg);
    llmSynced = true;
    llmModel = llmCfg.model;
  }

  return {
    resumeTitle: String(payload.resume_title || ''),
    activeResumeId: String(payload.active_resume_id || ''),
    resumes: Array.isArray(payload.resumes) ? payload.resumes : [],
    hasPdf: Boolean(payload.has_pdf),
    llmSynced,
    llmModel,
    educationCount: incoming.education.length,
    experienceCount: incoming.experience.length,
    projectCount: incoming.projects.length,
  };
}

export async function checkAppliedOnCareerHub(url: string, title: string): Promise<AppliedMatch[]> {
  try {
    const qs = new URLSearchParams({ url: url || '', title: title || '' });
    const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/check-applied?${qs.toString()}`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
    });
    if (!resp.ok) return [];
    const data = await resp.json();
    return Array.isArray(data?.matches) ? data.matches : [];
  } catch {
    return [];
  }
}

export interface HarvestedFormField {
  label: string;
  value: string;
  section: string;
  group?: string;
  occurrence?: number;
}

/**
 * 将用户在网页表单里手动补填的字段回存到本机 Career Hub（标准字段优先，其余存入自定义字段），
 * 保存后立即重新同步回扩展侧边栏。
 */
export async function learnFieldsToCareerHub(
  fields: Array<{ label: string; value: string; section?: string; group?: string; occurrence?: number }>,
  overwrite = false
): Promise<{ totalSaved: number; addedStandard: string[]; addedCustom: string[] }> {
  const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/learn-profile`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ fields, overwrite }),
  });
  if (!resp.ok) {
    let detail = `回存失败 (${resp.status})`;
    try {
      const data = await resp.json();
      if (data?.detail) detail = String(data.detail);
    } catch { /* ignore */ }
    throw new Error(detail);
  }
  const data = await resp.json();
  await syncFromCareerHub();
  return {
    totalSaved: Number(data.total_saved || 0),
    addedStandard: Array.isArray(data.added_standard) ? data.added_standard : [],
    addedCustom: Array.isArray(data.added_custom) ? data.added_custom : [],
  };
}

/**
 * 将当前浏览的招聘页一键登记到本机 Career Hub 的「投递追踪」（自动去重并关联当前简历版本）。
 */
export async function pushCurrentTabToCareerHub(targetWindowId?: number): Promise<{ company: string; position: string }> {
  const query = typeof targetWindowId === 'number'
    ? { active: true, windowId: targetWindowId }
    : { active: true, currentWindow: true };
  const [tab] = await chrome.tabs.query(query);
  const title = (tab?.title || '').trim();
  const url = (tab?.url || '').trim();
  const parts = title.split(/[-_|｜·]/).map(s => s.trim()).filter(Boolean);
  const position = parts[0]?.slice(0, 40) || title.slice(0, 40) || '网申投递';
  const company = parts[1]?.slice(0, 40) || (url ? new URL(url).hostname : '未知公司');

  const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ company, position, url, channel: '官网', note: '通过 Career Hub 网申助手登记' }),
  });
  if (!resp.ok) {
    let detail = `登记失败 (${resp.status})`;
    try {
      const data = await resp.json();
      if (data?.detail) detail = String(data.detail);
    } catch { /* ignore */ }
    throw new Error(detail);
  }
  return { company, position };
}
