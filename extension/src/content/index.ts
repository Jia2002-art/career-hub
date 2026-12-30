import { FormDetector, isElementVisible, isSelectableReadOnly, querySelectorAllDeep } from './formDetector';
import { FormFiller, type FillSection } from './formFiller';
import { OpenQuestionDetector } from './openQuestionDetector';
import { groupPageScanFields, type PageScanField, type PageScanSection } from './pageScan';
import { extractApplicationPageMetadata } from './applicationRecordMetadata.ts';
import { createVisualRegionFillController } from './visualRegionFill.ts';
import { FieldMatcher } from '../utils/fieldMatcher';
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

    // 先补足需要点击“添加”才会出现的动态经历行，再重新检测字段（快速填充/补充空项仅走本地规则，零弹窗；需要大模型补漏时使用「AI 扫描补填」）
    if (!onlyEmpty) {
      await formFiller.prepareDynamicSections(response.data, section);
    }
    detectedFields = formDetector.detectFields();

    const matchedFields = filterFieldsBySection(detectedFields, section);

    if (matchedFields.length === 0) {
      throw new Error('未检测到可填充的表单字段');
    }

    // 填充表单（仅填字段，不自动上传简历附件，避免触发站点解析覆盖刚填好的表单）
    let filledCount = 0;
    let skippedCount = 0;
    const res = await formFiller.fillForm(matchedFields, response.data, {
      onlyEmpty,
      isFieldFilled: (el) => Boolean(getControlValue(el)),
    });
    filledCount = res.filledCount;
    skippedCount = res.skippedCount;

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
  let uploadedCount = 0;
  for (const fileInput of fileInputs) {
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

function harvestFilledFields(): Array<{ label: string; value: string; section: string; group: string }> {
  type RawEntry = { label: string; value: string; section: string; top: number; left: number };
  const rawItems: RawEntry[] = [];
  const cleanLabel = (s: string) =>
    s.replace(/^\s*[*＊]+\s*/, '').replace(/\s*[:：]\s*$/, '').replace(/\s+/g, ' ').trim();
  const isSkippedLabel = (label: string, value: string) =>
    !label ||
    label.length < 2 ||
    label.length > 26 ||
    label === value ||
    /^\d{4}[-/.年]\d{1,2}/.test(label) ||
    /^(请输入|请选择|搜索|验证码|语言|language|中文|english|删除|添加|上传|重新上传)/i.test(label);

  // 1) 标准表单控件（input / textarea / select / combobox）
  const elements = querySelectorAllDeep<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
    'input:not([type="hidden"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]):not([type="password"]):not([type="search"]), textarea, select, [role="combobox"]'
  );
  for (const el of elements) {
    if (!isElementVisible(el) || el.disabled) continue;
    const value = getControlValue(el);
    if (!value || value.length > 300) continue;

    const ids = FieldMatcher.extractIdentifiers(el);
    const label = cleanLabel(ids.labelText || el.getAttribute('aria-label') || '');
    if (isSkippedLabel(label, value)) continue;

    const r = el.getBoundingClientRect();
    const section = getPageSectionName(toPageScanSection(getElementSection(el)));
    rawItems.push({ label, value, section, top: r.top, left: r.left });
  }

  // 2) 兼容北森 Phoenix / 自定义 React 下拉框、日期框、学校联想框（无可见 <input>，由 label 包装 + 右侧/下方值容器组成）
  const labelNodes = querySelectorAllDeep<HTMLElement>(
    'label, [class*="label"], [class*="Label"], [class*="field-name"], [class*="fieldName"], span, div'
  );
  for (const node of labelNodes) {
    if (!isElementVisible(node)) continue;
    if (node.querySelector('input, textarea, select')) continue;
    // 只看叶子或只含星号/短内联子节点的标签节点，避免整块容器
    if (node.children.length > 2) continue;
    if (node.closest('nav, aside, header, footer, button, [role="button"], [class*="step"], [class*="Step"], [class*="menu"], [class*="sidebar"]')) {
      continue;
    }
    const label = cleanLabel(node.textContent || '');
    if (!label || label.length < 2 || label.length > 18) continue;
    if (/^\d{4}[-/.年]\d{1,2}|^\d+(\.\d+)?$|^(请输入|请选择|必填|选填|删除|添加|上一步|下一步|预览|中文|english|申请信息|基本信息|个人信息|教育经历|实习经历|工作经历|项目经历|获奖情况|附加信息|求职意向|联系方式|简历附件)$/i.test(label)) {
      continue;
    }

    const lr = node.getBoundingClientRect();
    if (lr.width > 220 || lr.height > 44) continue;

    // 向上跳出仅包裹当前标签（含红色 * 号）的容器，最多 4 层，找到紧邻的值容器
    let valHost: HTMLElement | null = null;
    let cur: HTMLElement | null = node;
    for (let depth = 0; cur && depth < 4; depth += 1) {
      const next = cur.nextElementSibling as HTMLElement | null;
      if (next && isElementVisible(next)) {
        const vr = next.getBoundingClientRect();
        const isRight = vr.left >= lr.right - 20 && Math.abs(vr.top - lr.top) < 44;
        const isBelow = vr.top >= lr.bottom - 10 && vr.top - lr.bottom < 36 && Math.abs(vr.left - lr.left) < 60;
        if (isRight || isBelow) {
          valHost = next;
          break;
        }
      }
      const parent: HTMLElement | null = cur.parentElement;
      if (!parent || parent === document.body || parent.querySelector('input, textarea, select')) break;
      const parentClean = cleanLabel(parent.textContent || '');
      if (parentClean !== label) break;
      cur = parent;
    }

    if (!valHost) continue;
    const vr = valHost.getBoundingClientRect();
    // 值容器应像单个输入/下拉框（不能包含多个控件或嵌套子字段标签）
    if (
      vr.width < 60 ||
      vr.height > 140 ||
      valHost.querySelectorAll('input:not([type="hidden"]), textarea, select').length > 1 ||
      valHost.querySelector('label, [class*="form-item"], [class*="formItem"]')
    ) {
      continue;
    }

    let value = '';
    const innerControl = valHost.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
      'input:not([type="hidden"]):not([type="file"]), textarea, select'
    );
    if (innerControl) {
      value = getControlValue(innerControl);
    }
    if (!value) {
      // 无内部控件时，仅当 valHost 确实是带边框/控件类名的输入或下拉框才读其文本，避免把灰色提示文案（如“无准确的毕业时间可填写预计毕业时间”）误当成值
      const vs = window.getComputedStyle(valHost);
      const hasBorder = parseFloat(vs.borderTopWidth || '0') > 0 || parseFloat(vs.borderBottomWidth || '0') > 0;
      const clsStr = String(valHost.className || '');
      const looksLikeControl = hasBorder || /(select|picker|input|value|control|date|combobox)/i.test(clsStr);
      if (looksLikeControl) {
        const txt = (valHost.innerText || valHost.textContent || '')
          .replace(/\b(必填|选填|不能为空)\b/g, '')
          .replace(/\s+/g, ' ')
          .trim();
        if (
          txt &&
          txt.length <= 200 &&
          !/^(请选择|请输入|select|please\s|无准确|可填写|请填写|例如|提示|说明|注[：:]|最多|不超过)/i.test(txt) &&
          !/(必填项未填写|不能为空|请填写|请选择)/.test(txt)
        ) {
          value = txt;
        }
      }
    }
    if (!value || isSkippedLabel(label, value)) continue;

    const section = getPageSectionName(toPageScanSection(getElementSection(valHost)));
    rawItems.push({ label, value, section, top: vr.top, left: vr.left });
  }

  // 按视觉阅读顺序（从上到下，同行从左到右）排序，并合并同一位置的重复采集
  rawItems.sort((a, b) => (Math.abs(a.top - b.top) <= 14 ? a.left - b.left : a.top - b.top));
  const merged: RawEntry[] = [];
  for (const item of rawItems) {
    const dup = merged.find(
      m => m.label === item.label && m.value === item.value && Math.abs(m.top - item.top) < 28 && Math.abs(m.left - item.left) < 120
    );
    if (!dup) merged.push(item);
  }

  // 为重复区块（教育经历 / 实习经历 / 项目经历 / 奖项）建立父子归属（如：教育经历 › 苏州大学 / 河南工业大学）
  const activeGroupBySection = new Map<string, string>();
  const labelsInCurrentGroup = new Map<string, Set<string>>();
  const occurrences = new Map<string, number>();
  const groupCounter = new Map<string, number>();
  const seen = new Set<string>();
  const out: Array<{ label: string; value: string; section: string; group: string; occurrence: number }> = [];

  for (const item of merged) {
    const isEducationKey = item.section === '教育经历' && /学校|院校|大学/.test(item.label) && !/类型|级别|地址/.test(item.label);
    const isExpKey = item.section === '实习经历' && /公司|单位|企业|机构/.test(item.label) && !/规模|行业|性质|地址/.test(item.label);
    const isProjKey = item.section === '项目经历' && /项目名称|项目名|^项目$/.test(item.label);
    const isAwardKey =
      item.section === '奖项 / 荣誉' &&
      /获奖项|获奖名称|奖项名称|荣誉名称|奖励名称|证书名称|^奖项$|^荣誉$|^证书$/.test(item.label);

    if (isEducationKey || isExpKey || isProjKey || isAwardKey) {
      const key = JSON.stringify([item.section, item.value]);
      occurrences.set(key, (occurrences.get(key) || 0) + 1);
      activeGroupBySection.set(item.section, item.value);
      labelsInCurrentGroup.set(item.section, new Set([item.label]));
    } else {
      const seenLabels = labelsInCurrentGroup.get(item.section) || new Set<string>();
      if (seenLabels.has(item.label) && item.section !== '基本信息' && item.section !== '其它表单') {
        const nextIdx = (groupCounter.get(item.section) || 1) + 1;
        groupCounter.set(item.section, nextIdx);
        activeGroupBySection.set(item.section, `第${nextIdx}段`);
        labelsInCurrentGroup.set(item.section, new Set([item.label]));
      } else {
        seenLabels.add(item.label);
        labelsInCurrentGroup.set(item.section, seenLabels);
      }
    }

    const group = activeGroupBySection.get(item.section) || '';
    const occurrence = occurrences.get(JSON.stringify([item.section, group])) || 1;
    const dedupKey = JSON.stringify([item.section, group, occurrence, item.label, item.value]);
    if (seen.has(dedupKey)) continue;
    seen.add(dedupKey);
    out.push({ label: item.label, value: item.value, section: item.section, group, occurrence });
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
    detectedFields = formDetector.detectFields();
    const unmatched = formDetector.getUnmatchedFields();
    sendResponse({
      success: true,
      data: {
        count: detectedFields.length,
        totalInputs: detectedFields.length + unmatched.length,
        unmatchedLabels: unmatched.slice(0, 6).map(u => u.identifiers.labelText || u.identifiers.placeholder || '(无标签)'),
        fields: detectedFields.map((f) => ({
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
