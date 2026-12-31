import { FormDetector, isElementVisible, isSelectableReadOnly, querySelectorAllDeep } from './formDetector';
import { FormFiller, type FillSection } from './formFiller';
import { OpenQuestionDetector } from './openQuestionDetector';
import { groupPageScanFields, type PageScanField, type PageScanSection } from './pageScan';
import { extractApplicationPageMetadata } from './applicationRecordMetadata.ts';
import { createVisualRegionFillController } from './visualRegionFill.ts';
import { FieldMatcher } from '../utils/fieldMatcher';
import { ensureSectionCardCounts, scanFormCards } from './domFormEngine';
import type {
  DetectedField,
  FocusedFieldWriteResult,
  Message,
  MessageResponse,
  UserProfile,
} from '../shared/types';

async function sendRuntimeMessage<T = any>(message: Message): Promise<MessageResponse<T>> {
  try {
    return await chrome.runtime.sendMessage(message) as MessageResponse<T>;
  } catch (error) {
    return {
      success: false,
      error: error instanceof Error ? error.message : 'Unknown error',
    };
  }
}

console.log('Content script loaded');

// 初始化
const formDetector = new FormDetector();
const formFiller = new FormFiller();
const visualRegionFillController = createVisualRegionFillController({
  sendRuntimeMessage,
  fillElementValues: (values, shouldContinue) => formFiller.fillElementValues(
    values as Parameters<FormFiller['fillElementValues']>[0],
    shouldContinue,
  ),
});
let detectedFields: DetectedField[] = [];
let lastFocusedControl:
  | HTMLInputElement
  | HTMLTextAreaElement
  | HTMLSelectElement
  | null = null;

document.addEventListener('focusin', (event) => {
  const target = event.target;
  if (isWritableControl(target)) {
    lastFocusedControl = target;
  }
}, true);

function isWritableControl(
  target: EventTarget | null
): target is HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement {
  if (
    !(target instanceof HTMLInputElement) &&
    !(target instanceof HTMLTextAreaElement) &&
    !(target instanceof HTMLSelectElement)
  ) {
    return false;
  }
  if (target.disabled) return false;

  if (target instanceof HTMLInputElement) {
    const unsupportedTypes = new Set([
      'hidden',
      'file',
      'button',
      'submit',
      'reset',
      'checkbox',
      'radio',
      'image',
    ]);
    if (unsupportedTypes.has(target.type.toLowerCase())) return false;
    if (target.readOnly) {
      return target.getAttribute('role') === 'combobox' && Boolean(target.closest('.ud__select'));
    }
  }

  if (target instanceof HTMLTextAreaElement && target.readOnly) return false;
  return true;
}

async function applyValueToFocusedControl(value: string): Promise<FocusedFieldWriteResult> {
  if (!lastFocusedControl) {
    return { written: false, reason: 'NO_FOCUSED_FIELD' };
  }
  if (!lastFocusedControl.isConnected) {
    lastFocusedControl = null;
    return { written: false, reason: 'FIELD_DETACHED' };
  }
  if (!isWritableControl(lastFocusedControl)) {
    return { written: false, reason: 'FIELD_NOT_WRITABLE' };
  }

  const written = await formFiller.fillFocusedControl(lastFocusedControl, value);
  return written
    ? { written: true }
    : { written: false, reason: 'VALUE_REJECTED' };
}

// 页面加载完成后检测表单
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initializeDetection);
} else {
  initializeDetection();
}

function initializeDetection() {
  // 延迟检测，等待动态内容加载（不在普通网页随意注入 DOM 按钮）
  setTimeout(() => {
    detectedFields = formDetector.detectFields();
  }, 1000);

  // 开始监听 DOM 变化
  formDetector.startObserving((fields) => {
    detectedFields = fields;
    if (fields.length > 0) {
      console.log(`Re-detected ${fields.length} fields`);
    }
  });
}

// 处理填充按钮点击
async function handleFillButtonClick() {
  await fillSection('all');
}

async function handleAIPageFill() {
  const status = showAIRegionStatus('正在扫描整页表单...');
  const requestId = crypto.randomUUID();
  let cancelled = false;

  status.setCancelHandler(async () => {
    if (cancelled) return;
    cancelled = true;
    status.update('正在终止 AI 扫描填充...');
    await sendRuntimeMessage({
      type: 'CANCEL_AI_FILL',
      payload: { requestId },
    });
    status.update('AI 扫描填充已终止', 'warning');
  });

  try {
    const response = await sendRuntimeMessage<UserProfile>({
      type: 'GET_USER_PROFILE',
    });
    if (!response.success || !response.data) {
      throw new Error('请先在插件选项页面中设置个人信息');
    }

    await formFiller.prepareDynamicSections(response.data, 'all');
    detectedFields = formDetector.detectFields();
    const scannedFields = collectPageScanFields();
    const groups = groupPageScanFields(scannedFields);
    const fieldsByIndex = new Map(scannedFields.map(field => [field.index, field]));
    let filledCount = 0;

    // 同步处理页面上的单选组（如腾讯文档的性别、最高学历）
    const radioRes = await formFiller.fillRadioGroups(response.data, true);
    filledCount += radioRes.filledCount;

    if (scannedFields.length === 0 && filledCount === 0) {
      status.update('未检测到可扫描的空白表单字段', 'warning');
      return;
    }

    for (const group of groups) {
      if (cancelled) return;
      const fields = group.fields
        .map(field => fieldsByIndex.get(field.index))
        .filter((field): field is ScannedPageField => Boolean(field));
      if (fields.length === 0) continue;

      status.update(`AI 正在扫描${getPageSectionName(group.section)}：${fields.length} 个字段...`);
      filledCount += await fillPageScanGroup(
        group.section,
        fields,
        requestId,
        () => !cancelled,
      );
    }

    if (cancelled) return;

    status.update(`AI 扫描填充完成：已填 ${filledCount} 项`, 'success');
  } catch (error) {
    if (cancelled) return;
    console.error('AI page scan fill failed:', error);
    status.update(
      `AI 扫描填充失败：${error instanceof Error ? error.message : '未知错误'}`,
      'error',
    );
  }
}

function isFileInputAlreadyUploaded(input: HTMLInputElement): boolean {
  if (input.files && input.files.length > 0) return true;
  let cur: HTMLElement | null = input.parentElement;
  for (let depth = 0; cur && depth < 4 && cur !== document.body; depth += 1) {
    const txt = (cur.textContent || '').replace(/\s+/g, ' ').trim();
    if (txt.length <= 200 && /(重新上传|替换简历|已上传|\.pdf\b|\.docx?\b)/i.test(txt)) {
      return true;
    }
    cur = cur.parentElement;
  }
  return false;
}

async function fillSection(
  section: FillSection,
  onlyEmpty = false,
): Promise<{ filledCount: number; skippedCount: number; uploadedCount: number }> {
  try {
    // 获取用户资料
    const response = await sendRuntimeMessage<UserProfile>({
      type: 'GET_USER_PROFILE'
    });

    if (!response.success || !response.data) {
      throw new Error('请先在 Career Hub 设置求职资料！');
    }

    // 无论是快速填充还是补充空项，都先比对教育/实习/项目/奖项当前卡片数与资料条数，不足时自动点击对应区块的「+ 添加」补齐
    await ensureSectionCardCounts(response.data, section);
    const cards = scanFormCards();
    const scopedCards = section === 'all' ? cards : cards.filter(c => c.section === section);
    const customSectionTitles = new Set((response.data.customSections || []).map(s => s.title.trim()));
    const totalMatchable = scopedCards.reduce(
      (sum, c) =>
        sum +
        c.fields.filter(
          f =>
            (f.confidence >= 0.5 && f.fieldType !== 'unknown') ||
            (customSectionTitles.has(c.sectionLabel.trim()) && Boolean(f.label))
        ).length,
      0
    );

    if (totalMatchable === 0) {
      throw new Error('未检测到可填充的表单字段');
    }

    // 填充表单（仅填字段，不自动上传简历附件，避免触发站点解析覆盖刚填好的表单）
    const res = await formFiller.fillCards(scopedCards, response.data, { onlyEmpty });
    const filledCount = res.filledCount;
    const skippedCount = res.skippedCount;

    // 显示成功消息
    if (filledCount > 0) {
      showSuccessMessage();
    }
    return { filledCount, skippedCount, uploadedCount: 0 };
  } catch (error) {
    console.error('Fill form error:', error);
    throw error;
  }
}

async function handleUploadResumeOnly(): Promise<{ uploadedCount: number; fileName: string }> {
  const response = await sendRuntimeMessage<UserProfile>({ type: 'GET_USER_PROFILE' });
  if (!response.success || !response.data?.resume?.fileData) {
    throw new Error('Career Hub 尚未同步简历 PDF，请先点「同步资料」');
  }
  const fileInputs = formDetector.findFileInputs();
  if (fileInputs.length === 0) {
    throw new Error('当前页面未检测到简历上传框（<input type="file">）');
  }
  // 优先只传到明确的「上传简历」框（如 #resumeKey），避免同时误传到「上传附件 / 上传照片 / 作品集」
  const scoreResumeInput = (inp: HTMLInputElement): number => {
    const meta = `${inp.id} ${inp.name} ${inp.getAttribute('aria-label') || ''} ${inp.parentElement?.parentElement?.textContent || ''}`.toLowerCase();
    let score = 0;
    if (/resume|cv|简历/.test(meta)) score += 10;
    if (/ocr|idcard|front|back|人像面|国徽面|身份证/.test(meta)) score -= 12;
    if (/附件|作品|照片|头像|portrait|avatar|photo/.test(meta) && !/上传简历|简历格式/.test(meta)) score -= 8;
    if (/video\/|audio\//.test(inp.accept || '')) score -= 6;
    return score;
  };
  const sortedInputs = [...fileInputs].sort((a, b) => scoreResumeInput(b) - scoreResumeInput(a));
  const targets = sortedInputs.length > 1 && scoreResumeInput(sortedInputs[0]) > scoreResumeInput(sortedInputs[1])
    ? [sortedInputs[0]]
    : sortedInputs;
  let uploadedCount = 0;
  for (const fileInput of targets) {
    try {
      await formFiller.uploadResume(
        fileInput,
        response.data.resume.fileData,
        response.data.resume.fileName,
      );
      uploadedCount += 1;
    } catch (error) {
      console.error('Failed to upload resume to input:', error);
    }
  }
  if (uploadedCount === 0) {
    throw new Error('简历上传未生效，请手动点击页面上传按钮');
  }
  showSuccessMessage();
  return { uploadedCount, fileName: response.data.resume.fileName };
}

function filterFieldsBySection(fields: DetectedField[], section: FillSection): DetectedField[] {
  if (section === 'all') return fields;

  return fields.filter(field => getElementSection(field.element) === section);
}

function getElementSection(element: Element): FillSection | null {
  const matchText = (raw: string): FillSection | null => {
    const text = raw.replace(/\s+/g, ' ').trim();
    if (/教育经历|教育背景|学历信息/.test(text)) return 'education';
    if (/实习经历|工作经历|实习\/工作/.test(text)) return 'experience';
    if (/项目经历|项目经验/.test(text)) return 'projects';
    if (/奖项|荣誉|获奖|证书|资格/.test(text)) return 'awards';
    if (/基本信息|个人信息|求职意向/.test(text)) return 'personal';
    return null;
  };

  const module = element.closest<HTMLElement>(
    '[class*=applyFormModuleWrapper], [data-form-module], [data-section], section, fieldset'
  );
  if (module) {
    const found = matchText(module.textContent || '');
    if (found) return found;
  }

  // 向上寻找带标题的容器
  let cur: HTMLElement | null = element.parentElement;
  for (let depth = 0; cur && depth < 10; depth += 1) {
    const heading = cur.querySelector(
      ':scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > [class*="title"], :scope > [class*="header"], :scope > [class*="Title"], :scope > [class*="Header"]'
    );
    if (heading?.textContent && heading.textContent.trim().length <= 24) {
      const found = matchText(heading.textContent);
      if (found) return found;
    }
    cur = cur.parentElement;
  }

  // 兜底：按视觉位置找元素正上方（同一栏内）最近的可见区块标题，严格排除右侧步骤导航条
  const elRect = element.getBoundingClientRect();
  let bestSection: FillSection | null = null;
  let bestDist = Infinity;
  const headingNodes = document.querySelectorAll<HTMLElement>(
    'h1, h2, h3, h4, [class*="title"], [class*="Title"], [class*="header"], [class*="Header"]'
  );
  for (const node of Array.from(headingNodes)) {
    if (node.querySelector('input, textarea, select')) continue;
    if (node.closest('nav, aside, [class*="step"], [class*="Step"], [class*="anchor"], [class*="Anchor"], [class*="menu"], [class*="sidebar"], [class*="Sidebar"]')) {
      continue;
    }
    const txt = (node.textContent || '').replace(/\s+/g, ' ').trim();
    if (!txt || txt.length > 20) continue;
    const sec = matchText(txt);
    if (!sec) continue;
    const r = node.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    // 标题必须在表单左缘附近（不能在当前控件右侧很远的地方）且位于控件上方
    if (r.left <= elRect.left + 120 && r.top <= elRect.top + 8) {
      const dist = elRect.top - r.top;
      if (dist < bestDist) {
        bestDist = dist;
        bestSection = sec;
      }
    }
  }
  return bestSection;
}

function startAIRegionSelection() {
  visualRegionFillController.beginVisualRegionFill();
}

type ScannedPageField = PageScanField & {
  element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
};

function collectPageScanFields(): ScannedPageField[] {
  const elements = querySelectorAllDeep<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
    'input:not([type="hidden"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [role="combobox"]',
  ).filter(element => {
    if (!isElementVisible(element) || element.disabled) return false;
    if ('readOnly' in element && element.readOnly && !isSelectableReadOnly(element)) {
      return false;
    }
    return !/password|captcha|one-time-code|验证码|密码/i.test([element.type, element.name,
      element.id, element.autocomplete, FieldMatcher.extractIdentifiers(element).labelText].join(' '));
  });
  const rowCounters = new Map<string, number>();

  return elements.map((element, index) => {
    const container = element.closest<HTMLElement>(
      '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name], ' +
      '.el-form-item, .ant-form-item, .arco-form-item, .t-form__item, .n-form-item, ' +
      '.form-item, [class*="form-item"], [class*="formItem"], [class*="field-item"], [class*="fieldItem"], ' +
      '.question-main-content, .question',
    );
    const ids = FieldMatcher.extractIdentifiers(element);
    const name = (
      element.getAttribute('data-form-field-name') ||
      container?.getAttribute('data-form-field-name') ||
      element.getAttribute('data-form-field-id') ||
      container?.getAttribute('data-form-field-id') ||
      ids.name ||
      ''
    ).trim();
    const label = (
      ids.labelText ||
      element.getAttribute('aria-label') ||
      element.getAttribute('placeholder') ||
      ''
    ).trim();
    const section = toPageScanSection(getElementSection(element));
    const key = JSON.stringify([section, name, label]);
    const occurrence = rowCounters.get(key) || 0;
    rowCounters.set(key, occurrence + 1);
    const dateInputs = isDateRangeControl(name, label) && container
      ? Array.from(container.querySelectorAll('input:not([type="hidden"]), textarea, select'))
        .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left)
      : [];
    const datePosition = dateInputs.indexOf(element);
    const isDateRange = dateInputs.length > 0;
    const context = `${getPageSectionName(section)}；${(container?.textContent || element.parentElement?.textContent || '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 300)}`;

    return {
      element,
      index,
      rowIndex: isDateRange ? Math.floor(occurrence / 2) : occurrence,
      section,
      name,
      label,
      type: isDateRange
        ? (datePosition === 1 ? 'date-end' : 'date-start')
        : (isSelectableReadOnly(element) ? 'combobox' : element.tagName.toLowerCase()),
      options: getKnownOptions(label, name),
      context,
    };
  }).filter(field => !getControlValue(field.element));
}

function getControlValue(element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): string {
  if (element instanceof HTMLSelectElement) {
    return Array.from(element.selectedOptions).filter(o => o.value)
      .map(o => o.text.trim() || o.value).join('、');
  }
  const direct = (element.value || '').trim();
  if (direct && !/^(请选择|请输入|select|please\s)/i.test(direct)) {
    return direct;
  }
  const container = element.closest<HTMLElement>(
    '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name], ' +
    '.el-select, .ant-select, .arco-select, .t-select, .n-select, [class*="select"], [class*="Select"], [class*="picker"], [class*="Picker"]'
  );
  const selectText = (
    container?.querySelector(
      '.ud__select__selector__selectItem, .ant-select-selection-item, ' +
      '.arco-select-view-value, .t-select__single, .n-base-selection-input__content, ' +
      '[class*="selected"], [class*="value"], [class*="Value"], [class*="text"]'
    )?.textContent || ''
  ).trim();
  if (selectText && selectText.length <= 120 && !/^(请选择|请输入|select|please\s)/i.test(selectText)) {
    return selectText;
  }
  return '';
}

function harvestFilledFields(): Array<{ label: string; value: string; section: string; group: string; occurrence: number }> {
  // 统一消费 domFormEngine 的「大区块 → 卡片 → 字段」扫描结果，保证与填表、清空口径完全一致
  const cards = scanFormCards();
  const seen = new Set<string>();
  const out: Array<{ label: string; value: string; section: string; group: string; occurrence: number }> = [];

  const groupOccurrence = new Map<string, number>();
  for (const card of cards) {
    const group = card.key || (card.index > 0 ? `第${card.index + 1}段` : '');
    const occKey = `${card.sectionLabel}\u0000${group}`;
    const occurrence = (groupOccurrence.get(occKey) || 0) + 1;
    groupOccurrence.set(occKey, occurrence);
    for (const field of card.fields) {
      const value = (field.value || '').trim();
      const label = (field.label || '').trim();
      if (
        !value ||
        !label ||
        label === value ||
        (/手机|电话|phone/i.test(label) && /^\+\d{1,4}$/.test(value)) ||
        /^\d{4}[-/.年]\d{1,2}/.test(label) ||
        /^(请输入|请选择|搜索|验证码|切换语言|中文|english|删除|添加)/i.test(label)
      ) {
        continue;
      }
      const dedupKey = JSON.stringify([card.sectionLabel, group, occurrence, label, value]);
      if (seen.has(dedupKey)) continue;
      seen.add(dedupKey);
      out.push({ label: label.slice(0, 50), value: value.slice(0, 300), section: card.sectionLabel, group, occurrence });
    }
  }
  return out;
}

function isDateRangeControl(name: string, label: string): boolean {
  return name === 'start_end_time' || label === '起止时间';
}

function toPageScanSection(section: FillSection | null): PageScanSection {
  return section && section !== 'all' ? section : 'other';
}

function getPageSectionName(section: PageScanSection): string {
  return {
    personal: '基本信息',
    education: '教育经历',
    experience: '实习经历',
    projects: '项目经历',
    awards: '奖项 / 荣誉',
    other: '其它表单',
  }[section];
}

async function fillPageScanGroup(
  section: PageScanSection,
  fields: ScannedPageField[],
  requestId: string,
  shouldContinue: () => boolean,
): Promise<number> {
  const response = await sendRuntimeMessage<Record<string, string>>({
    type: 'AI_FILL_SECTION',
    payload: {
      requestId,
      section,
      domain: window.location.hostname,
      fields: fields.map(field => ({
        index: field.index,
        rowIndex: field.rowIndex,
        name: field.name,
        label: field.label,
        type: field.type,
        options: field.options,
        context: field.context,
      })),
    },
  });

  if (!response.success || !response.data) {
    throw new Error(response.error || 'AI 未返回扫描结果');
  }

  const values = Object.entries(response.data)
    .map(([index, value]) => {
      const field = fields.find(item => item.index === Number(index));
      if (!field || typeof value !== 'string' || !value.trim() || !shouldContinue()
          || getControlValue(field.element) || !field.element.isConnected) return null;
      const approved = window.confirm(['AI 建议，来源及置信度未经验证，请核对后确认',
        getPageSectionName(section), field.label || field.name, value].join('\n'));
      console.info('AI_FILL_SECTION', { section, index: field.index, approved });
      return approved ? { element: field.element, value } : null;
    })
    .filter((item): item is {
      element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
      value: string;
    } => Boolean(item))
    .sort((a, b) => getDateRangeFillPriority(a.element) - getDateRangeFillPriority(b.element));

  return formFiller.fillElementValues(values, shouldContinue, el => !getControlValue(el));
}

function showAIRegionStatus(initialText: string) {
  const element = document.createElement('div');
  const textElement = document.createElement('span');
  const cancelButton = document.createElement('button');
  element.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:1000005;max-width:440px;padding:12px 14px;border-radius:8px;background:#24262d;color:#fff;box-shadow:0 6px 24px rgba(0,0,0,.28);font:500 13px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;display:flex;align-items:center;gap:12px;';
  textElement.textContent = initialText;
  cancelButton.type = 'button';
  cancelButton.textContent = '终止';
  cancelButton.style.cssText = 'flex:none;padding:5px 10px;border:1px solid rgba(255,255,255,.65);border-radius:5px;background:transparent;color:#fff;cursor:pointer;font:500 12px inherit;';
  element.append(textElement, cancelButton);
  document.body.appendChild(element);

  return {
    setCancelHandler(handler: () => void | Promise<void>) {
      cancelButton.onclick = () => {
        cancelButton.disabled = true;
        cancelButton.textContent = '终止中';
        void handler();
      };
    },
    update(text: string, type: 'normal' | 'success' | 'warning' | 'error' = 'normal') {
      textElement.textContent = text;
      element.style.background = type === 'success'
        ? '#15803d'
        : type === 'warning'
          ? '#a16207'
          : type === 'error'
            ? '#b91c1c'
            : '#24262d';
      if (type !== 'normal') {
        cancelButton.remove();
        setTimeout(() => element.remove(), 5000);
      }
    },
  };
}

function getKnownOptions(label: string, name: string): string[] {
  if (label === '学历类型' || name === 'education_type') {
    return ['海外及港澳台', '统招全日制', '统招非全日制', '自考', '其他'];
  }
  if (label === '学历' || name === 'degree') {
    return ['高中', '专科', '本科', '硕士', '博士'];
  }
  return [];
}

function getDateRangeFillPriority(element: Element): number {
  const container = element.closest<HTMLElement>(
    '[data-form-field-id="start_end_time"], [data-form-field-name="start_end_time"], [data-form-field-i18n-name="起止时间"]'
  );
  if (!container) return 2;

  const inputs = Array.from(
    container.querySelectorAll('input:not([type="hidden"]), textarea, select')
  ).sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
  return inputs.indexOf(element) === 1 ? 0 : 1;
}

// 使用 LLM 增强字段检测
async function enhanceDetectionWithLLM() {
  const unmatched = formDetector.getUnmatchedFields();
  if (unmatched.length === 0) return;

  try {
    const payload = {
      fields: unmatched.map((f, i) => ({
        index: i,
        name: f.identifiers.name,
        id: f.identifiers.id,
        placeholder: f.identifiers.placeholder,
        labelText: f.identifiers.labelText,
        type: f.identifiers.type,
      })),
      domain: window.location.hostname,
    };

    const response = await sendRuntimeMessage({
      type: 'MATCH_FIELDS_LLM',
      payload,
    });

    if (response.success && response.data) {
      const mappings = response.data as Record<string, string>;
      for (const [indexStr, fieldType] of Object.entries(mappings)) {
        const idx = parseInt(indexStr);
        if (fieldType !== 'unknown' && unmatched[idx]) {
          if (!window.confirm('模型推测（未经验证）：' + unmatched[idx].identifiers.labelText + ' → ' + fieldType + '，允许使用资料填入？')) continue;
          detectedFields.push({
            element: unmatched[idx].element,
            fieldType,
            confidence: 0.75,
          });
        }
      }
    }
  } catch (error) {
    console.warn('LLM field matching failed:', error);
  }
}

// 注入 AI 生成按钮到开放性问题旁
function injectAIButtons() {
  const detector = new OpenQuestionDetector();
  const openFields = detector.detect();

  for (const field of openFields) {
    if (field.element.parentElement?.querySelector('.ai-gen-btn')) continue;

    const btn = document.createElement('button');
    btn.className = 'ai-gen-btn';
    btn.textContent = 'AI 生成';
    btn.style.cssText = `
      margin-left: 8px; margin-top: 6px; padding: 4px 12px;
      background: linear-gradient(135deg, #667eea, #764ba2);
      color: white; border: none; border-radius: 4px;
      font-size: 12px; cursor: pointer; display: inline-block;
    `;

    btn.addEventListener('click', async (e) => {
      e.preventDefault();
      e.stopPropagation();
      btn.textContent = '生成中...';
      (btn as HTMLButtonElement).disabled = true;

      const response = await sendRuntimeMessage({
        type: 'GENERATE_ANSWER',
        payload: {
          questionText: field.questionText,
          context: field.context,
          fieldMaxLength: parseInt(field.element.getAttribute('maxlength') || '0') || undefined,
          language: /[一-鿿]/.test(field.questionText) ? 'zh' : 'en',
        },
      });

      if (response.success && response.data) {
        const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
          window.HTMLTextAreaElement.prototype, 'value'
        )?.set || Object.getOwnPropertyDescriptor(
          window.HTMLInputElement.prototype, 'value'
        )?.set;

        if (nativeInputValueSetter) {
          nativeInputValueSetter.call(field.element, response.data.answer);
        } else {
          field.element.value = response.data.answer;
        }
        field.element.dispatchEvent(new Event('input', { bubbles: true }));
        field.element.dispatchEvent(new Event('change', { bubbles: true }));
        field.element.style.border = '2px solid #667eea';
        btn.textContent = 'AI 生成 ✓';
      } else {
        btn.textContent = '生成失败';
        console.error('Generation failed:', response.error);
      }

      setTimeout(() => {
        btn.textContent = 'AI 生成';
        (btn as HTMLButtonElement).disabled = false;
      }, 3000);
    });

    field.element.insertAdjacentElement('afterend', btn);
  }
}

// 显示成功消息
function showSuccessMessage() {
  const message = document.createElement('div');
  message.style.cssText = `
    position: fixed;
    top: 20px;
    right: 20px;
    z-index: 1000000;
    background: #10b981;
    color: white;
    padding: 16px 24px;
    border-radius: 12px;
    box-shadow: 0 4px 20px rgba(0,0,0,0.15);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    font-size: 14px;
    font-weight: 500;
    display: flex;
    align-items: center;
    gap: 10px;
    animation: slideIn 0.3s ease;
  `;

  message.innerHTML = `
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
      <polyline points="20 6 9 17 4 12"></polyline>
    </svg>
    <span>表单填充成功！</span>
  `;

  document.body.appendChild(message);

  setTimeout(() => {
    message.style.animation = 'slideOut 0.3s ease';
    setTimeout(() => {
      document.body.removeChild(message);
    }, 300);
  }, 3000);
}

const pendingAISuggestions = new Map<number, HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>();

// 监听来自 popup 的消息
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === 'GET_APPLICATION_PAGE_METADATA') {
    sendResponse({
      success: true,
      data: extractApplicationPageMetadata(document, window.location.href),
    });
    return true;
  }

  if (message.type === 'DETECT_FIELDS') {
    const cards = scanFormCards();
    const allFields = cards.flatMap(c => c.fields);
    const matched = allFields.filter(f => f.confidence >= 0.5 && f.fieldType !== 'unknown');
    sendResponse({
      success: true,
      data: {
        count: matched.length,
        totalInputs: allFields.length,
        unmatchedLabels: allFields
          .filter(f => f.confidence < 0.5 || f.fieldType === 'unknown')
          .slice(0, 6)
          .map(f => f.label || f.placeholder || '(无标签)'),
        fields: matched.map((f) => ({
          fieldType: f.fieldType,
          confidence: f.confidence
        }))
      }
    });
    return true;
  }

  if (message.type === 'FILL_FORM') {
    const onlyEmpty = Boolean(message.payload?.onlyEmpty);
    fillSection('all', onlyEmpty).then((result) => {
      sendResponse({ success: true, data: result });
    }).catch((error) => {
      sendResponse({ success: false, error: error instanceof Error ? error.message : '填充表单失败' });
    });
    return true;
  }

  if (message.type === 'UPLOAD_RESUME_ONLY') {
    handleUploadResumeOnly().then((result) => {
      sendResponse({ success: true, data: result });
    }).catch((error) => {
      sendResponse({ success: false, error: error instanceof Error ? error.message : '上传简历失败' });
    });
    return true;
  }

  if (message.type === 'CLEAR_FORM') {
    formFiller.clearForm().then((clearedCount) => {
      sendResponse({ success: true, data: { clearedCount } });
    }).catch((error) => {
      sendResponse({ success: false, error: error instanceof Error ? error.message : '清空表单失败' });
    });
    return true;
  }

  if (message.type === 'EXPORT_DOM_DIAGNOSTICS') {
    try {
      const cards = scanFormCards();
      const summary = {
        host: window.location.hostname,
        title: document.title,
        cards: cards.map(c => ({
          section: c.sectionLabel,
          index: c.index,
          key: c.key,
          fields: c.fields.map(f => ({
            kind: f.kind,
            label: f.label,
            fieldType: f.fieldType,
            readOnly: f.readOnly,
            hasValue: Boolean(f.value),
            tag: f.element.tagName,
            cls: String(f.element.className || '').slice(0, 60),
          })),
        })),
        dateWidgets: Array.from(
          document.querySelectorAll<HTMLElement>('.atsx-date-picker, [class*="date-picker"], [class*="datePicker"], [data-type="date"]')
        ).slice(0, 4).map(el => el.outerHTML.slice(0, 500)),
        uploadWidgets: Array.from(
          document.querySelectorAll<HTMLElement>('[class*="uploadFile"], [class*="upload-file"], [data-type="file"], input[type="file"]')
        ).slice(0, 5).map(el => (el.tagName === 'INPUT' ? (el.parentElement || el) : el).outerHTML.slice(0, 500)),
      };
      sendResponse({ success: true, data: summary });
    } catch (error) {
      sendResponse({ success: false, error: error instanceof Error ? error.message : '导出诊断失败' });
    }
    return true;
  }

  if (message.type === 'HARVEST_FILLED_FIELDS') {
    try {
      const fields = harvestFilledFields();
      sendResponse({ success: true, data: { fields } });
    } catch (error) {
      sendResponse({
        success: false,
        error: error instanceof Error ? error.message : '读取表单字段失败',
      });
    }
    return true;
  }

async function collectAIScanSuggestions(): Promise<{
  suggestions: Array<{ index: number; section: string; label: string; value: string }>;
  radioFilled: number;
}> {
  const response = await sendRuntimeMessage<UserProfile>({ type: 'GET_USER_PROFILE' });
  if (!response.success || !response.data) {
    throw new Error('请先在 Career Hub 设置个人信息');
  }
  await formFiller.prepareDynamicSections(response.data, 'all');
  detectedFields = formDetector.detectFields();
  const scannedFields = collectPageScanFields();
  const groups = groupPageScanFields(scannedFields);
  const fieldsByIndex = new Map(scannedFields.map(field => [field.index, field]));
  const radioRes = await formFiller.fillRadioGroups(response.data, true);

  pendingAISuggestions.clear();
  const suggestions: Array<{ index: number; section: string; label: string; value: string }> = [];
  const requestId = crypto.randomUUID();

  for (const group of groups) {
    const fields = group.fields
      .map(field => fieldsByIndex.get(field.index))
      .filter((field): field is ScannedPageField => Boolean(field));
    if (fields.length === 0) continue;

    const aiResp = await sendRuntimeMessage<Record<string, string>>({
      type: 'AI_FILL_SECTION',
      payload: {
        requestId,
        section: group.section,
        domain: window.location.hostname,
        fields: fields.map(field => ({
          index: field.index,
          rowIndex: field.rowIndex,
          name: field.name,
          label: field.label,
          type: field.type,
          options: field.options,
          context: field.context,
        })),
      },
    });
    if (!aiResp.success || !aiResp.data) continue;
    for (const [idxStr, val] of Object.entries(aiResp.data)) {
      const idx = Number(idxStr);
      const field = fields.find(item => item.index === idx);
      if (!field || typeof val !== 'string' || !val.trim() || getControlValue(field.element) || !field.element.isConnected) {
        continue;
      }
      pendingAISuggestions.set(idx, field.element);
      suggestions.push({
        index: idx,
        section: getPageSectionName(group.section),
        label: field.label || field.name || `字段 #${idx}`,
        value: val.trim(),
      });
    }
  }
  return { suggestions, radioFilled: radioRes.filledCount };
}

async function applyAIScanSuggestions(items: Array<{ index: number; value: string }>): Promise<number> {
  const values = items
    .map(({ index, value }) => {
      const el = pendingAISuggestions.get(index);
      if (!el || !el.isConnected || !value.trim()) return null;
      return { element: el, value: value.trim() };
    })
    .filter((x): x is { element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement; value: string } => Boolean(x))
    .sort((a, b) => getDateRangeFillPriority(a.element) - getDateRangeFillPriority(b.element));
  const filled = await formFiller.fillElementValues(values, () => true, el => !getControlValue(el));
  pendingAISuggestions.clear();
  if (filled > 0) showSuccessMessage();
  return filled;
}

  if (message.type === 'COLLECT_AI_SCAN_SUGGESTIONS') {
    collectAIScanSuggestions().then((data) => {
      sendResponse({ success: true, data });
    }).catch((error) => {
      sendResponse({
        success: false,
        error: error instanceof Error ? error.message : 'AI 扫描失败',
      });
    });
    return true;
  }

  if (message.type === 'APPLY_AI_SCAN_SUGGESTIONS') {
    const items = Array.isArray(message.payload?.items) ? message.payload.items : [];
    applyAIScanSuggestions(items).then((filledCount) => {
      sendResponse({ success: true, data: { filledCount } });
    }).catch((error) => {
      sendResponse({
        success: false,
        error: error instanceof Error ? error.message : '应用 AI 建议失败',
      });
    });
    return true;
  }

  if (message.type === 'START_AI_PAGE_FILL') {
    handleAIPageFill().then(() => {
      sendResponse({ success: true });
    }).catch((error) => {
      sendResponse({
        success: false,
        error: error instanceof Error ? error.message : 'AI 扫描填充失败',
      });
    });
    return true;
  }

  if (message.type === 'START_AI_REGION_FILL') {
    startAIRegionSelection();
    sendResponse({ success: true });
    return true;
  }

  if (message.type === 'APPLY_FOCUSED_FIELD') {
    applyValueToFocusedControl(message.payload.value).then((result) => {
      sendResponse({ success: true, data: result });
    }).catch((error) => {
      sendResponse({
        success: false,
        error: error instanceof Error ? error.message : '写入目标字段失败',
      });
    });
    return true;
  }
});

// 添加 CSS 动画
const style = document.createElement('style');
style.textContent = `
  @keyframes slideIn {
    from {
      transform: translateX(400px);
      opacity: 0;
    }
    to {
      transform: translateX(0);
      opacity: 1;
    }
  }

  @keyframes slideOut {
    from {
      transform: translateX(0);
      opacity: 1;
    }
    to {
      transform: translateX(400px);
      opacity: 0;
    }
  }
`;
document.head.appendChild(style);
