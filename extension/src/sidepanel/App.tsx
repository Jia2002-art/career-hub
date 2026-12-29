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
import { openCareerHubTab, pushCurrentTabToCareerHub, syncFromCareerHub } from '../shared/careerHubBridge';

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
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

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
    chrome.storage.onChanged.addListener(handleStorageChange);
    return () => {
      chrome.storage.onChanged.removeListener(handleStorageChange);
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

  const bootAndSync = async () => {
    setLoading(true);
    try {
      // 打开侧边栏时静默从本机 Career Hub 同步最新资料、PDF 与模型 API 配置
      await syncFromCareerHub();
    } catch {
      // 本机服务未启动时仍使用上次缓存的资料
    }
    await loadInitialData();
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

  const handleQuickFill = async () => {
    if (actionBusy) return;
    setActionBusy('fill');
    try {
      const tab = await getActiveTab();
      const res = await sendMessageToActiveTab<{ filledCount?: number }>(tab.id!, { type: 'FILL_FORM' });
      const n = res.data?.filledCount;
      showToast(
        res.success
          ? `✓ 快速填充完成${typeof n === 'number' ? `（匹配 ${n} 个字段）` : ''}，请核对后自行提交`
          : `填充失败：${res.error || '未知错误'}`
      );
    } catch (e) {
      showToast(e instanceof Error ? e.message : '快速填充失败');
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
      const res = await sendMessageToActiveTab(tab.id!, { type: 'START_AI_PAGE_FILL' });
      showToast(res.success ? '✓ 已启动 AI 扫描填充（使用 Career Hub 模型配置）' : `AI 扫描失败：${res.error || '未知错误'}`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'AI 扫描填充失败');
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
          </div>
        </div>
        <p className="panel-subtitle">{subtitleText}</p>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 6, marginTop: 10 }}>
          <button
            className="primary-action"
            style={{ padding: '7px 6px', fontSize: 12 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleQuickFill()}
          >
            {actionBusy === 'fill' ? '填充中...' : '⚡ 快速填充'}
          </button>
          <button
            className="pip-button"
            style={{ padding: '7px 6px', fontSize: 12 }}
            disabled={!profile || !!actionBusy}
            onClick={() => void handleAIScanFill()}
          >
            {actionBusy === 'ai-scan' ? '扫描中...' : '✨ AI 扫描'}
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

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 6, marginTop: 6 }}>
          <button
            className="settings-button"
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            disabled={!!actionBusy}
            onClick={() => void handleManualSync()}
          >
            {actionBusy === 'sync' ? '同步中...' : '⬇ 同步资料'}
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
            style={{ padding: '6px 4px', fontSize: 11.5 }}
            onClick={() => openCareerHubTab('apps')}
          >
            投递追踪 ↗
          </button>
        </div>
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
