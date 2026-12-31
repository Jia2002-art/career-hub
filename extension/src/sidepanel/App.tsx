import { useEffect, useRef, useState } from 'react';
import { MessageService } from '../shared/message';
import type {
  FocusedFieldWriteResult,
  Message,
  MessageResponse,
  UserProfile,
} from '../shared/types';
import type { LLMConfig } from '../services/llm/types';
import {
  getSidepanelModeFromSearch,
  getTargetWindowIdFromSearch,
  openInfoFloatWindow,
} from './navigation';
import { ProfileSections } from './ProfileSections.tsx';
import { shouldReloadProfile } from '../shared/profileStorageChange';
import {
  checkAppliedOnCareerHub,
  learnFieldsToCareerHub,
  openCareerHubTab,
  pushCurrentTabToCareerHub,
  syncFromCareerHub,
  type AppliedMatch,
  type CareerHubResumeOption,
  type HarvestedFormField,
} from '../shared/careerHubBridge';
import { decodeQrFromImageSource, isHttpUrl } from './qrScanner';

type DocumentPictureInPictureApi = {
  window: Window | null;
  requestWindow(options?: {
    width?: number;
    height?: number;
    disallowReturnToOpener?: boolean;
    preferInitialWindowPlacement?: boolean;
  }): Promise<Window>;
};

const locationSearch = typeof window === 'undefined' ? '' : window.location.search;
const targetWindowId = getTargetWindowIdFromSearch(locationSearch);
const subtitleText = '本浮窗保持常驻，仅点击右上角关闭按钮才会收起。先点击网页输入框再点下方字段可直接写入并复制。';
const hasTargetWindowId = typeof targetWindowId === 'number';
const TOAST_DURATION_MS = 2400;
const sidepanelMode = getSidepanelModeFromSearch(locationSearch);
const isFloatMode = sidepanelMode === 'float';

export default function App() {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [workingKey, setWorkingKey] = useState<string | null>(null);
  const [pipWindow, setPipWindow] = useState<Window | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState<string>('');
  const [harvested, setHarvested] = useState<Array<HarvestedFormField & { id: string; checked: boolean; isNew: boolean }> | null>(null);
  const [harvestOverwrite, setHarvestOverwrite] = useState(false);
  const [aiSuggestions, setAiSuggestions] = useState<Array<{ index: number; section: string; label: string; value: string; checked: boolean }> | null>(null);
  const [qrResults, setQrResults] = useState<string[] | null>(null);
  const [appliedMatches, setAppliedMatches] = useState<AppliedMatch[]>([]);
  const [resumeOptions, setResumeOptions] = useState<CareerHubResumeOption[]>([]);
  const [activeResumeId, setActiveResumeId] = useState<string>('');
  const [currentTabTitle, setCurrentTabTitle] = useState<string>('');
  const [pageStats, setPageStats] = useState<{ totalInputs: number; count: number } | null>(null);
  const qrFileInputRef = useRef<HTMLInputElement | null>(null);
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastAutoSyncRef = useRef<number>(0);

  useEffect(() => {
    void bootAndSync();
    const handleStorageChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      areaName: string
    ) => {
      if (shouldReloadProfile(changes, areaName)) {
        void loadInitialData();
      }
    };
    const handleFocusSync = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - lastAutoSyncRef.current < 3000) return;
      lastAutoSyncRef.current = now;
      void syncFromCareerHub().then(() => loadInitialData()).catch(() => undefined);
    };
    chrome.storage.onChanged.addListener(handleStorageChange);
    window.addEventListener('focus', handleFocusSync);
    document.addEventListener('visibilitychange', handleFocusSync);
    return () => {
      chrome.storage.onChanged.removeListener(handleStorageChange);
      window.removeEventListener('focus', handleFocusSync);
      document.removeEventListener('visibilitychange', handleFocusSync);
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    };
  }, []);

  const showToast = (text: string) => {
    setToast(text);
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(null), TOAST_DURATION_MS);
  };

  const loadInitialData = async () => {
    const profileResponse = await MessageService.sendMessage<UserProfile>({
      type: 'GET_USER_PROFILE',
    });
    setProfile(profileResponse.success && profileResponse.data ? profileResponse.data : null);
    setLoading(false);
  };

  const bootAndSync = async (resumeId = '') => {
    setLoading(true);
    try {
      // 打开侧边栏时静默从本机 Career Hub 同步最新资料、PDF 与模型 API 配置
      const syncRes = await syncFromCareerHub(resumeId);
      setResumeOptions(syncRes.resumes || []);
      setActiveResumeId(syncRes.activeResumeId || '');
    } catch {
      // 本机服务未启动时仍使用上次缓存的资料
    }
    await loadInitialData();
    void refreshPageStats();
  };

  const handleSwitchResume = async (nextResumeId: string) => {
    setActiveResumeId(nextResumeId);
    try {
      const syncRes = await syncFromCareerHub(nextResumeId);
      setResumeOptions(syncRes.resumes || []);
      await loadInitialData();
      showToast(`✓ 已切换简历：${syncRes.resumeTitle || '所选简历'}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : '切换简历失败');
    }
  };

  const refreshPageStats = async () => {
    try {
      const tab = await getActiveTab();
      setCurrentTabTitle(tab.title || '');
      void checkAppliedOnCareerHub(tab.url || '', tab.title || '').then(setAppliedMatches);
      const res = await sendMessageToActiveTab<{ count: number; totalInputs?: number }>(tab.id!, {
        type: 'DETECT_FIELDS',
      });
      if (res.success && res.data) {
        setPageStats({
          count: res.data.count || 0,
          totalInputs: res.data.totalInputs ?? res.data.count ?? 0,
        });
      }
    } catch {
      setPageStats(null);
    }
  };

  const getActiveTab = async () => {
    const query = hasTargetWindowId
      ? { active: true, windowId: targetWindowId }
      : { active: true, currentWindow: true };
    const [tab] = await chrome.tabs.query(query);
    if (!tab?.id) throw new Error('没有可用的当前招聘页');
    return tab;
  };

  const resolveBestFormFrameId = async (tabId: number): Promise<number> => {
    try {
      const results = await chrome.scripting.executeScript({
        target: { tabId, allFrames: true },
        func: () => {
          const countInRoot = (root: Document | ShadowRoot): number => {
            let count = 0;
            const els = root.querySelectorAll(
              'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [role="combobox"]'
            );
            for (const el of Array.from(els)) {
              const rect = el.getBoundingClientRect();
              if (rect.width > 0 && rect.height > 0) count += 1;
            }
            const all = root.querySelectorAll('*');
            for (const node of Array.from(all)) {
              if ((node as HTMLElement).shadowRoot) {
                count += countInRoot((node as HTMLElement).shadowRoot!);
              }
            }
            return count;
          };
          return countInRoot(document);
        },
      });
      let bestFrameId = 0;
      let bestCount = -1;
      for (const item of results) {
        const count = typeof item.result === 'number' ? item.result : 0;
        if (count > bestCount) {
          bestCount = count;
          bestFrameId = item.frameId;
        }
      }
      return bestFrameId;
    } catch {
      return 0;
    }
  };

  const sendMessageToActiveTab = async <T,>(tabId: number, message: Message): Promise<MessageResponse<T>> => {
    const frameId = await resolveBestFormFrameId(tabId);
    let response = await MessageService.sendMessageToTab<T>(tabId, message, frameId);
    if (!response.success && /Receiving end does not exist|Could not establish connection/i.test(response.error || '')) {
      await chrome.scripting.executeScript({
        target: { tabId, frameIds: [frameId] },
        files: ['content.js'],
      });
      response = await MessageService.sendMessageToTab<T>(tabId, message, frameId);
    }
    return response;
  };

  const ensureLlmSynced = async (): Promise<void> => {
    let resp = await MessageService.sendMessage<LLMConfig>({ type: 'GET_LLM_CONFIG' });
    if (!resp.success || !resp.data?.apiKey?.trim() || !resp.data?.model?.trim()) {
      try {
        await syncFromCareerHub();
      } catch {
        throw new Error('无法连接本机 Career Hub，请确认 python run.py tray 正在运行');
      }
      resp = await MessageService.sendMessage<LLMConfig>({ type: 'GET_LLM_CONFIG' });
    }
    if (!resp.success || !resp.data?.apiKey?.trim() || !resp.data?.model?.trim()) {
      openCareerHubTab('chat');
      throw new Error('请先在 Career Hub「AI 对话 → 模型配置」中填写 API Key');
    }
  };

  const handleQuickFill = async (onlyEmpty = false) => {
    if (actionBusy) return;
    setActionBusy(onlyEmpty ? 'fill-empty' : 'fill');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{
        filledCount?: number;
        skippedCount?: number;
        uploadedCount?: number;
      }>(tab.id!, { type: 'FILL_FORM', payload: { onlyEmpty } });
      if (!res.success) {
        showToast(`${onlyEmpty ? '补充填写' : '填充'}失败：${res.error || '未知错误'}`);
        return;
      }
      const filled = res.data?.filledCount ?? 0;
      const skipped = res.data?.skippedCount ?? 0;
      const uploaded = res.data?.uploadedCount ?? 0;
      const uploadNote = uploaded > 0 ? ` + 已上传简历` : '';
      if (onlyEmpty) {
        showToast(
          filled > 0 || uploaded > 0
            ? `✓ 补充完成：补填 ${filled} 项${uploadNote}（跳过 ${skipped} 项已填）`
            : `当前识别到的 ${skipped} 项均已有值，无需补充`
        );
      } else {
        showToast(`✓ 快速填充完成（匹配 ${filled} 项${uploadNote}），请核对后自行提交`);
      }
      void refreshPageStats();
    } catch (e) {
      showToast(e instanceof Error ? e.message : '填充失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleExportDiagnostics = async () => {
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<Record<string, unknown>>(tab.id!, {
        type: 'EXPORT_DOM_DIAGNOSTICS',
      });
      if (!res.success || !res.data) {
        showToast(`导出诊断失败：${res.error || '未知错误'}`);
        return;
      }
      await navigator.clipboard.writeText(JSON.stringify(res.data, null, 2));
      showToast('✓ 已复制脱敏 DOM 诊断信息，直接 Ctrl+V 发给助手即可');
    } catch (e) {
      showToast(e instanceof Error ? e.message : '导出诊断失败');
    }
  };

  const handleClearForm = async () => {
    if (actionBusy) return;
    setActionBusy('clear');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{ clearedCount?: number }>(tab.id!, {
        type: 'CLEAR_FORM',
      });
      if (!res.success) {
        showToast(`清空失败：${res.error || '未知错误'}`);
        return;
      }
      const n = res.data?.clearedCount ?? 0;
      showToast(n > 0 ? `✓ 已清空 ${n} 个输入框内容` : '当前没有可清空的已填输入框');
      void refreshPageStats();
    } catch (e) {
      showToast(e instanceof Error ? e.message : '清空表单失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleUploadResume = async () => {
    if (actionBusy) return;
    setActionBusy('upload-resume');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{ uploadedCount?: number; fileName?: string }>(tab.id!, {
        type: 'UPLOAD_RESUME_ONLY',
      });
      if (!res.success) {
        showToast(`上传简历失败：${res.error || '未知错误'}`);
        return;
      }
      showToast(`✓ 已上传简历：${res.data?.fileName || '最新 PDF'}`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : '上传简历失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleAIScanFill = async () => {
    if (actionBusy) return;
    setActionBusy('ai-scan');
    try {
      await ensureLlmSynced();
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{
        suggestions?: Array<{ index: number; section: string; label: string; value: string }>;
        radioFilled?: number;
      }>(tab.id!, { type: 'COLLECT_AI_SCAN_SUGGESTIONS' });
      if (!res.success) {
        showToast(`AI 扫描失败：${res.error || '未知错误'}`);
        return;
      }
      const list = res.data?.suggestions || [];
      const radioFilled = res.data?.radioFilled || 0;
      if (list.length === 0) {
        showToast(radioFilled > 0 ? `✓ 已补填 ${radioFilled} 项单选，无其它空白字段建议` : '未检测到需要 AI 补填的空白字段');
        return;
      }
      setAiSuggestions(list.map(it => ({ ...it, checked: true })));
      showToast(`✓ AI 生成 ${list.length} 项建议，核对后点「应用所选」一键填入`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'AI 扫描填充失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleApplyAISuggestions = async () => {
    if (!aiSuggestions || actionBusy) return;
    const picked = aiSuggestions.filter(it => it.checked && it.value.trim());
    if (picked.length === 0) {
      showToast('请至少勾选一条建议');
      return;
    }
    setActionBusy('ai-apply');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{ filledCount?: number }>(tab.id!, {
        type: 'APPLY_AI_SCAN_SUGGESTIONS',
        payload: { items: picked.map(({ index, value }) => ({ index, value })) },
      });
      if (!res.success) {
        showToast(`应用失败：${res.error || '未知错误'}`);
        return;
      }
      setAiSuggestions(null);
      showToast(`✓ 已按 AI 建议填入 ${res.data?.filledCount ?? picked.length} 项`);
      void refreshPageStats();
    } catch (e) {
      showToast(e instanceof Error ? e.message : '应用 AI 建议失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleAIRegionFill = async () => {
    if (actionBusy) return;
    setActionBusy('ai-region');
    try {
      await ensureLlmSynced();
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab(tab.id!, { type: 'START_AI_REGION_FILL' });
      showToast(res.success ? '请在网页上框选需要补填的区域（Esc 取消）' : `启动框选失败：${res.error || '未知错误'}`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'AI 框选补填失败');
    } finally {
      setActionBusy('');
    }
  };

  const collectExistingValues = (p: UserProfile | null): Set<string> => {
    const vals = new Set<string>();
    const add = (v: unknown) => {
      if (typeof v === 'string' && v.trim()) vals.add(v.trim().toLowerCase());
    };
    if (!p) return vals;
    Object.values(p.personal || {}).forEach(add);
    (p.education || []).forEach(e => Object.values(e || {}).forEach(add));
    (p.experience || []).forEach(e => Object.values(e || {}).forEach(add));
    (p.projects || []).forEach(e => Object.values(e || {}).forEach(add));
    (p.awards || []).forEach(e => Object.values(e || {}).forEach(add));
    (p.skills || []).forEach(add);
    (p.customInformation || []).forEach(c => add(c?.content));
    return vals;
  };

  const handleHarvestForm = async () => {
    if (actionBusy) return;
    setActionBusy('harvest');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{ fields?: HarvestedFormField[] }>(tab.id!, {
        type: 'HARVEST_FILLED_FIELDS',
      });
      if (!res.success) {
        showToast(`读取表单失败：${res.error || '未知错误'}`);
        return;
      }
      const raw = res.data?.fields || [];
      if (raw.length === 0) {
        showToast('当前页面没有已填写的表单字段可回存');
        return;
      }
      const existing = collectExistingValues(profile);
      const items = raw.map((f, idx) => {
        const isNew = !existing.has(f.value.trim().toLowerCase());
        return { ...f, id: `${idx}-${f.label}`, checked: isNew, isNew };
      });
      setHarvested(items);
      const newCount = items.filter(i => i.isNew).length;
      showToast(`读取到 ${items.length} 项已填字段（其中 ${newCount} 项为新内容），请勾选后保存`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : '读取表单字段失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleSaveHarvested = async () => {
    if (!harvested || actionBusy) return;
    const selected = harvested.filter(i => i.checked);
    if (selected.length === 0) {
      showToast('请至少勾选 1 个要回存的字段');
      return;
    }
    setActionBusy('save-harvest');
    try {
      const res = await learnFieldsToCareerHub(
        selected.map(({ label, value, section, group, occurrence }) => ({ label, value, section, group, occurrence })),
        harvestOverwrite
      );
      await loadInitialData();
      setHarvested(null);
      showToast(
        res.totalSaved > 0
          ? `✓ 已回存 ${res.totalSaved} 项字段到 Career Hub 并同步`
          : '所选字段在 Career Hub 中已有值（可勾选「覆盖已有值」后重试）'
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : '回存失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleManualSync = async () => {
    if (actionBusy) return;
    setActionBusy('sync');
    try {
      const res = await syncFromCareerHub();
      await loadInitialData();
      const extras = [
        res.hasPdf ? 'PDF' : '',
        res.llmSynced ? `AI(${res.llmModel})` : '',
      ].filter(Boolean).join(' + ');
      showToast(`✓ 已同步：教育${res.educationCount} · 实习${res.experienceCount} · 项目${res.projectCount}${extras ? ' · ' + extras : ''}`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : '同步失败');
    } finally {
      setActionBusy('');
    }
  };

  const handlePushApplication = async () => {
    if (actionBusy) return;
    setActionBusy('push');
    try {
      const r = await pushCurrentTabToCareerHub(hasTargetWindowId ? targetWindowId : undefined);
      showToast(`✓ 已登记「${r.company} · ${r.position}」到 Career Hub 投递追踪`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : '登记失败');
    } finally {
      setActionBusy('');
    }
  };

  const handleFieldClick = async (key: string, value: string) => {
    if (!value.trim() || workingKey) return;
    setWorkingKey(key);

    try {
      const tab = await getActiveTab();
      await MessageService.sendMessage<FocusedFieldWriteResult>({
        type: 'WRITE_FOCUSED_FIELD',
        payload: { tabId: tab.id!, value },
      }).catch(() => undefined);
    } catch {
      // 写入失败仍复制
    } finally {
      try {
        await navigator.clipboard.writeText(value);
        showToast('✓ 已写入并复制到剪贴板');
      } catch {
        // ignore
      }
      setWorkingKey(null);
    }
  };

  const handlePictureInPicture = async () => {
    if (pipWindow && !pipWindow.closed) {
      pipWindow.close();
      return;
    }

    const api = (
      window as Window & { documentPictureInPicture?: DocumentPictureInPictureApi }
    ).documentPictureInPicture;
    if (!api?.requestWindow) {
      showToast('当前浏览器不支持置顶小窗');
      return;
    }

    try {
      const root = document.getElementById('root');
      if (!root) throw new Error('信息面板尚未加载完成');

      const openerDocument = document;
      const pictureWindow = await api.requestWindow({
        width: 420,
        height: 760,
        disallowReturnToOpener: true,
        preferInitialWindowPlacement: true,
      });

      copyStylesToPictureWindow(openerDocument, pictureWindow.document);
      pictureWindow.document.title = 'Career Hub 网申置顶浮窗';
      pictureWindow.document.body.appendChild(root);
      setPipWindow(pictureWindow);

      pictureWindow.addEventListener('pagehide', () => {
        if (root.ownerDocument !== openerDocument) {
          openerDocument.body.appendChild(root);
        }
        setPipWindow(null);
      }, { once: true });

      if (hasTargetWindowId) {
        await chrome.windows.update(targetWindowId, { focused: true }).catch(() => undefined);
      }
    } catch {
      showToast('当前浏览器不支持置顶小窗');
    }
  };

  const handleOpenFloatWindow = async () => {
    try {
      await openInfoFloatWindow(hasTargetWindowId ? targetWindowId : undefined);
    } catch (error) {
      showToast(error instanceof Error ? error.message : '打开浮窗失败');
    }
  };

  const handleScanQrCode = async () => {
    if (actionBusy) return;
    setActionBusy('scan-qr');
    try {
      const tab = await getActiveTab();
      const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
      const decoded = await decodeQrFromImageSource(dataUrl);
      setQrResults(decoded);
      if (decoded.length > 0) {
        showToast(`✓ 识别到 ${decoded.length} 个二维码`);
      } else {
        showToast('当前可见区域未识别到二维码，可滚动到二维码处重试或选择图片');
      }
    } catch (error) {
      showToast(`扫码失败：${error instanceof Error ? error.message : '请确认当前为普通网页'}`);
    } finally {
      setActionBusy('');
    }
  };

  const handleQrImageFile = async (file: File | null | undefined) => {
    if (!file || actionBusy) return;
    setActionBusy('scan-qr');
    try {
      const decoded = await decodeQrFromImageSource(file);
      setQrResults(decoded);
      if (decoded.length > 0) {
        showToast(`✓ 从图片识别到 ${decoded.length} 个二维码`);
      } else {
        showToast('图片中未识别到二维码');
      }
    } catch (error) {
      showToast(`解析图片失败：${error instanceof Error ? error.message : '未知错误'}`);
    } finally {
      setActionBusy('');
      if (qrFileInputRef.current) qrFileInputRef.current.value = '';
    }
  };

  if (loading) {
    return <main className="panel-state">正在从 Career Hub 同步资料...</main>;
  }

  return (
    <main className="panel">
      <header className="panel-header">
        <div className="panel-header-main">
          <h1>Career Hub 网申助手</h1>
          <div className="header-actions">
            {!isFloatMode && (
              <button className="pip-button" onClick={() => void handleOpenFloatWindow()}>
                独立浮窗
              </button>
            )}
            {isFloatMode && (
              <button className="pip-button" onClick={handlePictureInPicture}>
                {pipWindow && !pipWindow.closed ? '退出置顶' : '置顶小窗'}
              </button>
            )}
            <button className="settings-button" onClick={() => openCareerHubTab('autofill')}>
              编辑资料
            </button>
            <button className="settings-button" onClick={() => openCareerHubTab('apps')}>
              投递
            </button>
          </div>
        </div>
        <p className="panel-subtitle">{subtitleText}</p>

        {appliedMatches.length > 0 && (
          <div style={{
            marginTop: 8, padding: '6px 8px', borderRadius: 6,
            background: '#fef3c7', border: '1px solid #f59e0b', color: '#92400e', fontSize: 11.5,
          }}>
            ⚠️ 已投递记录：{appliedMatches.map(m => `${m.company}${m.position ? `·${m.position}` : ''}（${m.stage_label || '已投递'} ${m.applied_at || ''}）`).join('；')}
          </div>
        )}

        {resumeOptions.length > 1 && (
          <div style={{ marginTop: 8, display: 'flex', alignItems: 'center', gap: 6, fontSize: 11.5 }}>
            <span style={{ color: '#4b5563', flexShrink: 0 }}>当前简历：</span>
            <select
              value={activeResumeId}
              onChange={e => void handleSwitchResume(e.target.value)}
              style={{
                flex: 1, minWidth: 0, padding: '4px 6px', borderRadius: 6,
                border: '1px solid #d1d5db', fontSize: 11.5, background: '#fff',
              }}
            >
              {resumeOptions.map(r => {
                const roleHit = Boolean(
                  r.target_role && currentTabTitle &&
                  r.target_role.split(/[/、,，\s]+/).some(kw => kw.length >= 2 && currentTabTitle.toLowerCase().includes(kw.toLowerCase()))
                );
                return (
                  <option key={r.id} value={r.id}>
                    {roleHit ? '★推荐 ' : ''}{r.title} (v{r.current_version}){r.has_pdf ? '' : ' [无PDF]'}
                  </option>
                );
              })}
            </select>
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginTop: 10 }}>
          <button
            className="primary-action"
            style={{ padding: '7px 6px', fontSize: 12 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleQuickFill(false)}
          >
            {actionBusy === 'fill' ? '填充中...' : '⚡ 快速填充'}
          </button>
          <button
            className="primary-action"
            style={{ padding: '7px 6px', fontSize: 12, background: '#059669' }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleQuickFill(true)}
            title="只填当前为空的字段及未上传的简历附件，不覆盖已填内容"
          >
            {actionBusy === 'fill-empty' ? '补填中...' : '🧩 补充空项'}
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginTop: 6 }}>
          <button
            className="pip-button"
            style={{ padding: '7px 6px', fontSize: 12 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleAIScanFill()}
          >
            {actionBusy === 'ai-scan' ? '扫描中...' : '✨ AI 扫描补填'}
          </button>
          <button
            className="pip-button"
            style={{ padding: '7px 6px', fontSize: 12 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleAIRegionFill()}
          >
            {actionBusy === 'ai-region' ? '启动中...' : '🎯 框选补填'}
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginTop: 6 }}>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleUploadResume()}
            title="单独上传 Career Hub 同步的最新简历 PDF，避免与填表冲突"
          >
            {actionBusy === 'upload-resume' ? '上传中...' : '📄 上传简历'}
          </button>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            disabled={!!actionBusy}
            onClick={() => void handleClearForm()}
            title="清空当前表单页中已填写的文本输入框"
          >
            {actionBusy === 'clear' ? '清空中...' : '🧹 清空表单'}
          </button>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            disabled={!!actionBusy}
            onClick={() => void handleHarvestForm()}
          >
            {actionBusy === 'harvest' ? '读取中...' : '📝 回存新字段'}
          </button>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            disabled={!!actionBusy}
            onClick={() => void handlePushApplication()}
          >
            {actionBusy === 'push' ? '登记中...' : '⬆ 登记投递'}
          </button>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5, gridColumn: '1 / -1' }}
            disabled={!!actionBusy}
            onClick={() => void handleScanQrCode()}
            title="识别当前网页可见区域中的招聘二维码，直接打开链接或复制内容"
          >
            {actionBusy === 'scan-qr' ? '识别二维码中...' : '📷 扫二维码（识别当前页投递码）'}
          </button>
        </div>

        <input
          ref={qrFileInputRef}
          type="file"
          accept="image/*"
          style={{ display: 'none' }}
          onChange={e => void handleQrImageFile(e.target.files?.[0])}
        />

        {qrResults !== null && (
          <div
            style={{
              marginTop: 8, padding: 10, borderRadius: 8,
              border: '1px solid #bfdbfe', background: '#eff6ff', fontSize: 12,
            }}
            onPaste={e => {
              const imgItem = Array.from(e.clipboardData?.items || []).find(it => it.type.startsWith('image/'));
              if (imgItem) void handleQrImageFile(imgItem.getAsFile());
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong style={{ color: '#1e3a8a' }}>
                {qrResults.length > 0 ? `识别到 ${qrResults.length} 个二维码` : '未在当前屏幕识别到二维码'}
              </strong>
              <button
                type="button"
                style={{ background: 'none', border: 'none', color: '#6b7280', cursor: 'pointer', fontSize: 11, padding: 0 }}
                onClick={() => setQrResults(null)}
              >
                关闭
              </button>
            </div>
            {qrResults.length === 0 ? (
              <div style={{ color: '#4b5563', fontSize: 11.5, lineHeight: 1.5 }}>
                请将二维码完整滚动到屏幕内再点「扫二维码」，或直接选择本地海报图片：
                <div style={{ marginTop: 6 }}>
                  <button
                    type="button"
                    className="settings-button"
                    style={{ padding: '4px 10px', fontSize: 11.5 }}
                    onClick={() => qrFileInputRef.current?.click()}
                  >
                    选择图片扫码
                  </button>
                </div>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {qrResults.map((text, idx) => (
                  <div
                    key={`${idx}-${text}`}
                    style={{
                      background: '#fff', border: '1px solid #dbeafe', borderRadius: 6,
                      padding: '6px 8px', display: 'flex', flexDirection: 'column', gap: 6,
                    }}
                  >
                    <div style={{ wordBreak: 'break-all', color: '#111827', fontSize: 11.5 }}>{text}</div>
                    <div style={{ display: 'flex', gap: 6 }}>
                      {isHttpUrl(text) && (
                        <button
                          type="button"
                          className="primary-action"
                          style={{ padding: '4px 10px', fontSize: 11.5 }}
                          onClick={() => void chrome.tabs.create({ url: text })}
                        >
                          新标签页打开
                        </button>
                      )}
                      <button
                        type="button"
                        className="settings-button"
                        style={{ padding: '4px 10px', fontSize: 11.5 }}
                        onClick={() => {
                          void navigator.clipboard.writeText(text);
                          showToast('✓ 已复制二维码内容');
                        }}
                      >
                        复制内容
                      </button>
                    </div>
                  </div>
                ))}
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    style={{ background: 'none', border: 'none', color: '#2563eb', cursor: 'pointer', fontSize: 11, padding: 0 }}
                    onClick={() => qrFileInputRef.current?.click()}
                  >
                    或选择本地图片扫码
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        <div style={{
          marginTop: 8, padding: '4px 8px', borderRadius: 6, background: '#f3f4f6',
          fontSize: 11, color: '#4b5563', display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        }}>
          <span>
            {pageStats
              ? `当前页：检测到 ${pageStats.totalInputs} 个输入控件（规则识别 ${pageStats.count} 项）`
              : '当前页：点击右侧刷新检测表单控件'}
          </span>
          <span style={{ display: 'inline-flex', gap: 8 }}>
            <button
              type="button"
              style={{ background: 'none', border: 'none', color: '#2563eb', cursor: 'pointer', fontSize: 11, padding: 0 }}
              onClick={() => void refreshPageStats()}
            >
              刷新检测
            </button>
            <button
              type="button"
              style={{ background: 'none', border: 'none', color: '#6b7280', cursor: 'pointer', fontSize: 11, padding: 0 }}
              title="复制当前页脱敏后的控件 DOM 结构，便于快速适配新站点"
              onClick={() => void handleExportDiagnostics()}
            >
              复制诊断
            </button>
          </span>
        </div>

        {aiSuggestions && (
          <div style={{
            marginTop: 10, padding: 10, borderRadius: 8,
            border: '1px solid #c4b5fd', background: '#f5f3ff', fontSize: 12,
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong style={{ color: '#5b21b6' }}>✨ AI 补填建议（{aiSuggestions.filter(i => i.checked).length}/{aiSuggestions.length}）</strong>
              <button
                type="button"
                style={{ background: 'none', border: 'none', color: '#6b7280', cursor: 'pointer', fontSize: 11, padding: 0 }}
                onClick={() => setAiSuggestions(null)}
              >
                关闭
              </button>
            </div>
            <div style={{ maxHeight: 240, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 6 }}>
              {aiSuggestions.map(item => (
                <div
                  key={item.index}
                  style={{
                    background: '#fff', border: '1px solid #ddd6fe', borderRadius: 6,
                    padding: '6px 8px', display: 'flex', alignItems: 'flex-start', gap: 6,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={item.checked}
                    style={{ marginTop: 3 }}
                    onChange={e => setAiSuggestions(prev => prev ? prev.map(x => x.index === item.index ? { ...x, checked: e.target.checked } : x) : prev)}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 11, color: '#6b7280', marginBottom: 2 }}>
                      [{item.section}] {item.label}
                    </div>
                    <input
                      type="text"
                      value={item.value}
                      onChange={e => setAiSuggestions(prev => prev ? prev.map(x => x.index === item.index ? { ...x, value: e.target.value } : x) : prev)}
                      style={{
                        width: '100%', boxSizing: 'border-box', padding: '3px 6px',
                        border: '1px solid #e5e7eb', borderRadius: 4, fontSize: 11.5,
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
            <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
              <button
                className="primary-action"
                style={{ flex: 1, padding: '6px 8px', fontSize: 12, background: '#7c3aed' }}
                disabled={!!actionBusy}
                onClick={() => void handleApplyAISuggestions()}
              >
                {actionBusy === 'ai-apply' ? '应用中...' : `一键应用所选 (${aiSuggestions.filter(i => i.checked).length})`}
              </button>
              <button
                className="settings-button"
                style={{ padding: '6px 10px', fontSize: 12 }}
                onClick={() => setAiSuggestions(null)}
              >
                取消
              </button>
            </div>
          </div>
        )}

        {harvested && (
          <div style={{
            marginTop: 10, padding: 10, borderRadius: 8,
            border: '1px solid #d0d7de', background: '#f6f8fa', fontSize: 12,
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong>从当前表单回存到 Career Hub</strong>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 11, color: '#57606a' }}>
                <input
                  type="checkbox"
                  checked={harvestOverwrite}
                  onChange={e => setHarvestOverwrite(e.target.checked)}
                />
                覆盖已有值
              </label>
            </div>
            <div style={{ maxHeight: 280, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
              {Array.from(new Set(harvested.map(i => i.section))).map(secName => {
                const secItems = harvested.filter(i => i.section === secName);
                const secAllChecked = secItems.every(i => i.checked);
                const subGroups = Array.from(new Set(secItems.map(i => i.group ? i.group + ' #' + (i.occurrence || 1) : '')));
                return (
                  <div key={secName} style={{ border: '1px solid #d0d7de', borderRadius: 7, background: '#fff', padding: 6 }}>
                    <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 700, color: '#111827', marginBottom: 5, cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={secAllChecked}
                        onChange={e => {
                          const next = e.target.checked;
                          const ids = new Set(secItems.map(x => x.id));
                          setHarvested(prev => prev ? prev.map(x => ids.has(x.id) ? { ...x, checked: next } : x) : prev);
                        }}
                      />
                      <span>{secName}</span>
                      <span style={{ color: '#9ca3af', fontWeight: 400, fontSize: 10.5 }}>({secItems.length})</span>
                    </label>
                    <div style={{ paddingLeft: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {subGroups.map(grp => {
                        const grpItems = secItems.filter(i => (i.group ? i.group + ' #' + (i.occurrence || 1) : '') === grp);
                        const grpAllChecked = grpItems.every(i => i.checked);
                        const renderChildren = (list: typeof grpItems) => list.map(item => (
                          <label
                            key={item.id}
                            style={{
                              display: 'flex', alignItems: 'flex-start', gap: 6, padding: '3px 6px',
                              borderRadius: 5, background: '#f9fafb', border: '1px solid #f3f4f6', cursor: 'pointer',
                            }}
                          >
                            <input
                              type="checkbox"
                              checked={item.checked}
                              style={{ marginTop: 2 }}
                              onChange={e => setHarvested(prev => prev ? prev.map(x => x.id === item.id ? { ...x, checked: e.target.checked } : x) : prev)}
                            />
                            <span style={{ flex: 1, minWidth: 0, wordBreak: 'break-all' }}>
                              <span style={{ color: '#6b7280', fontSize: 11 }}>{item.label}</span>
                              {item.isNew && <span style={{ marginLeft: 4, color: '#2563eb', fontSize: 10 }}>新</span>}
                              <div style={{ color: '#111827', fontWeight: 500 }}>{item.value}</div>
                            </span>
                          </label>
                        ));
                        if (!grp) {
                          return <div key="__flat" style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>{renderChildren(grpItems)}</div>;
                        }
                        return (
                          <div key={grp} style={{ borderLeft: '2px solid #93c5fd', paddingLeft: 8, paddingTop: 2, paddingBottom: 2 }}>
                            <label style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 11.5, fontWeight: 600, color: '#1d4ed8', marginBottom: 4, cursor: 'pointer' }}>
                              <input
                                type="checkbox"
                                checked={grpAllChecked}
                                onChange={e => {
                                  const next = e.target.checked;
                                  const ids = new Set(grpItems.map(x => x.id));
                                  setHarvested(prev => prev ? prev.map(x => ids.has(x.id) ? { ...x, checked: next } : x) : prev);
                                }}
                              />
                              <span style={{ wordBreak: 'break-all' }}>{grp}</span>
                              <span style={{ color: '#9ca3af', fontWeight: 400, fontSize: 10 }}>({grpItems.length})</span>
                            </label>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                              {renderChildren(grpItems)}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
            <div style={{ display: 'flex', gap: 6, marginTop: 8 }}>
              <button
                className="primary-action"
                style={{ flex: 1, padding: '6px 8px', fontSize: 12 }}
                disabled={!!actionBusy}
                onClick={() => void handleSaveHarvested()}
              >
                {actionBusy === 'save-harvest' ? '保存中...' : `保存所选 (${harvested.filter(i => i.checked).length})`}
              </button>
              <button
                className="settings-button"
                style={{ padding: '6px 10px', fontSize: 12 }}
                onClick={() => setHarvested(null)}
              >
                取消
              </button>
            </div>
          </div>
        )}
      </header>

      {!profile ? (
        <section className="panel-state" style={{ minHeight: 200 }}>
          <p>尚未在 Career Hub 填写求职资料，请先前往填写并保存。</p>
          <button className="primary-action" onClick={() => openCareerHubTab('autofill')}>
            打开 Career Hub 求职资料
          </button>
        </section>
      ) : (
        <ProfileSections
          profile={profile}
          workingKey={workingKey}
          onFieldClick={handleFieldClick}
        />
      )}

      {toast && <div className="copy-toast" role="status">{toast}</div>}
    </main>
  );
}

function copyStylesToPictureWindow(source: Document, target: Document): void {
  for (const styleSheet of Array.from(source.styleSheets)) {
    try {
      const style = target.createElement('style');
      style.textContent = Array.from(styleSheet.cssRules)
        .map(rule => rule.cssText)
        .join('\n');
      target.head.appendChild(style);
    } catch {
      if (!styleSheet.href) continue;
      const link = target.createElement('link');
      link.rel = 'stylesheet';
      link.href = styleSheet.href;
      target.head.appendChild(link);
    }
  }
}
