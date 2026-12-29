import { StorageService, normalizeUserProfile } from './storage';
import type { UserProfile } from './types';

const CAREER_HUB_BASE = 'http://127.0.0.1:8000';

export interface CareerHubSyncResult {
  resumeTitle: string;
  hasPdf: boolean;
  educationCount: number;
  experienceCount: number;
  projectCount: number;
}

/**
 * 从本机 Career Hub 拉取个人资料、结构化简历经历与最新 PDF，
 * 合并写入当前激活的 Job-Application-Helper 简历档案（保留你在扩展里已手动补充的字段）。
 */
export async function syncFromCareerHub(): Promise<CareerHubSyncResult> {
  const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/jah-sync`, {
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
  const existing = await StorageService.getUserProfile();

  let merged: UserProfile;
  if (!existing) {
    merged = incoming;
  } else {
    const mergedPersonal = { ...existing.personal };
    for (const [k, v] of Object.entries(incoming.personal || {})) {
      if (v) {
        (mergedPersonal as Record<string, unknown>)[k] = v;
      }
    }
    const existingCustomNames = new Set((existing.customInformation || []).map(c => c.name));
    const addedCustom = (incoming.customInformation || []).filter(c => !existingCustomNames.has(c.name));
    const mergedSkills = incoming.skills.length
      ? incoming.skills
      : Array.from(new Set([...(existing.skills || []), ...(incoming.skills || [])]));

    merged = normalizeUserProfile({
      ...existing,
      personal: mergedPersonal,
      education: incoming.education.length ? incoming.education : existing.education,
      experience: incoming.experience.length ? incoming.experience : existing.experience,
      projects: incoming.projects.length ? incoming.projects : existing.projects,
      awards: incoming.awards.length ? incoming.awards : existing.awards,
      certifications: incoming.certifications.length ? incoming.certifications : existing.certifications,
      skills: mergedSkills,
      customInformation: [...(existing.customInformation || []), ...addedCustom],
      resume: incoming.resume || existing.resume,
    });
  }

  const saved = await StorageService.saveUserProfile(merged);
  if (!saved) {
    throw new Error('保存到扩展本地存储失败');
  }

  return {
    resumeTitle: String(payload.resume_title || ''),
    hasPdf: Boolean(payload.has_pdf),
    educationCount: merged.education.length,
    experienceCount: merged.experience.length,
    projectCount: merged.projects.length,
  };
}

/**
 * 将当前浏览的招聘页一键登记到本机 Career Hub 的「投递追踪」（自动去重并关联当前简历版本）。
 */
export async function pushCurrentTabToCareerHub(): Promise<{ company: string; position: string }> {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const title = (tab?.title || '').trim();
  const url = (tab?.url || '').trim();
  const parts = title.split(/[-_|｜·]/).map(s => s.trim()).filter(Boolean);
  const position = parts[0]?.slice(0, 40) || title.slice(0, 40) || '网申投递';
  const company = parts[1]?.slice(0, 40) || (url ? new URL(url).hostname : '未知公司');

  const resp = await fetch(`${CAREER_HUB_BASE}/api/extension/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ company, position, url, channel: '官网', note: '通过秋招网申助手登记' }),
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
