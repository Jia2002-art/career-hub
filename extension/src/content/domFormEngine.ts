/**
 * 统一 DOM 表单引擎（Single Source of Truth）。
 *
 * 核心设计原则：
 * 1. 「大区块 → 卡片（条目）→ 字段」三级结构化模型：
 *    快速填充、补充空项、AI 扫描、清空表单、回存新字段全部消费同一份扫描结果；
 *    整张卡片整体绑定到同一条 UserProfile 记录，从结构上杜绝多段教育/实习/项目跨段错位。
 * 2. DOM 变化差分（Mutation Diff）交互：
 *    点开下拉框/日历前监听 DOM 新增或新显现的浮层，直接在新浮层内按语义文本点选，
 *    不再依赖特定 UI 库（飞书 / 北森 / ElementUI / AntD / 腾讯文档）的私密类名。
 * 3. 几何 + 语义双信号标签提取：
 *    仅认位于控件框左侧或正上方的外部标签，自动过滤灰色提示文案与步骤导航条。
 */

import { DEGREE_OPTIONS, GENDER_OPTIONS } from '../shared/constants';
import type { UserProfile } from '../shared/types';
import { FieldType } from '../shared/types';
import { FieldMatcher } from '../utils/fieldMatcher';
import { isElementVisible, isSelectableReadOnly, querySelectorAllDeep } from './formDetector';

export type FormSectionKind = 'personal' | 'education' | 'experience' | 'projects' | 'awards' | 'language' | 'other';
export type ControlKind = 'text' | 'textarea' | 'select' | 'combobox' | 'date' | 'radio';

export interface FormFieldNode {
  id: string;
  section: FormSectionKind;
  sectionLabel: string;
  cardIndex: number;
  cardKey: string;
  kind: ControlKind;
  element: HTMLElement;
  radioOptions?: HTMLElement[];
  label: string;
  placeholder: string;
  value: string;
  readOnly: boolean;
  fieldType: FieldType;
  confidence: number;
  dateRole?: 'start' | 'end';
  datePart?: 'year' | 'month';
  rect: { top: number; left: number; width: number; height: number };
}

export interface FormCard {
  section: FormSectionKind;
  sectionLabel: string;
  index: number;
  key: string;
  fields: FormFieldNode[];
}

const SECTION_LABELS: Record<FormSectionKind, string> = {
  personal: '基本信息',
  education: '教育经历',
  experience: '实习经历',
  projects: '项目经历',
  awards: '奖项 / 荣誉',
  language: '语言能力',
  other: '其它表单',
};

const REPEATABLE_SECTIONS = new Set<FormSectionKind>(['education', 'experience', 'projects', 'awards', 'language']);

function cleanText(raw: string): string {
  return raw.replace(/\s+/g, ' ').trim();
}

function cleanLabel(raw: string): string {
  return raw
    .replace(/^\s*[*＊]+\s*/, '')
    .replace(/^\s*\d{1,2}\s*[.、．]?\s+/, '')
    .replace(/\s*[*＊]+\s*$/, '')
    .replace(/\s*[:：]\s*$/, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function norm(raw: string): string {
  return raw.replace(/\s+/g, '').toLowerCase();
}

function wait(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function isPlaceholderLike(raw: string): boolean {
  const s = raw.trim();
  return /^(请选择|请输入|未填写|年\/月(\/日)?|日期|select|please\s|无准确|可填写|请填写|例如|提示|说明|注[：:]|最多|不超过|必填项未填写|不能为空)/i.test(s) ||
    /^y{2,4}\s*[-/.]\s*m{1,2}(\s*[-/.]\s*d{1,2})?$/i.test(s);
}

/** 从控件或所属自定义下拉/日期包装内读取当前已填值 */
export function readControlValue(el: HTMLElement, kind?: ControlKind, radioOptions?: HTMLElement[]): string {
  if (kind === 'radio' && radioOptions) {
    const checked = radioOptions.find(opt => {
      const inp = opt.querySelector<HTMLInputElement>('input[type="radio"]');
      return Boolean(
        inp?.checked ||
        opt.getAttribute('aria-checked') === 'true' ||
        /\b(is-checked|checked|selected|active)\b/i.test(String(opt.className || ''))
      );
    });
    return checked ? cleanText(checked.textContent || '') : '';
  }

  if (el instanceof HTMLSelectElement) {
    const opt = el.selectedOptions?.[0];
    const txt = cleanText(opt?.textContent || el.value || '');
    return isPlaceholderLike(txt) ? '' : txt;
  }

  if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
    const direct = el.value.trim();
    if (direct && !isPlaceholderLike(direct)) return direct;
  }

  // 自定义下拉/日期控件：仅读取紧贴当前控件的选中值节点
  const box = el.closest<HTMLElement>(
    '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name], ' +
    '[class*="sd-Select-container"], [class*="sd-Input-container"], ' +
    '.phoenix-select, .ud__select, .atsx-select, .el-select, .ant-select, .arco-select, .t-select, .n-select, .form-date-main'
  ) || el;

  const valNode = box.querySelector<HTMLElement>(
    '[class*="sd-Input-display-value"], .phoenix-select__selected, .phoenix-select__value, .phoenix-select__single, ' +
    '.ud__select__selector__selectItem, .atsx-select-selection-selected-value, ' +
    '.ant-select-selection-item, .arco-select-view-value, .t-select__single, ' +
    '.n-base-selection-input__content, .form-ui-component-basic-text'
  );
  const candidate = cleanText(valNode?.textContent || (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement ? '' : el.innerText || el.textContent || ''));
  if (!candidate || candidate.length > 200 || isPlaceholderLike(candidate)) return '';
  return candidate;
}

/** 识别控件所属大区块（排除右侧步骤导航条与普通字段标签） */
export function resolveSection(element: Element): FormSectionKind {
  const matchHeading = (raw: string): FormSectionKind | null => {
    const t = cleanText(raw).replace(/^\s*[*＊]+\s*/, '').replace(/\s*[:：]\s*$/, '');
    // 字段级标签（如「外语证书/分数」「证书编号」「奖项名称」「资格证号」）绝不是大区块标题
    if (/分数|编号|号码|名称|类型|级别|等级|时间|日期|描述|详情|说明|内容|附件|扫描件|照片/.test(t)) {
      return null;
    }
    if (/教育经历|教育背景|学历信息/.test(t)) return 'education';
    if (/实习经历|工作经历|实习\/工作/.test(t)) return 'experience';
    if (/项目经历|项目经验/.test(t)) return 'projects';
    if (/奖项|荣誉|获奖|荣誉证书|资格证书|证书情况|证书与奖项/.test(t)) return 'awards';
    if (/语言能力|外语能力|语言水平/.test(t)) return 'language';
    if (/基本信息|基础信息|个人信息|求职意向/.test(t)) return 'personal';
    if (/自我评价|个人评价|自我介绍|个人总结|技能特长|专业技能|作品集|校园经历|社团经历|家庭成员|家庭信息|附加信息|补充信息/.test(t)) {
      return 'other';
    }
    return null;
  };

  const moduleEl = element.closest<HTMLElement>(
    '[class*=applyFormModuleWrapper], [data-form-module], [data-section], section, fieldset'
  );
  if (moduleEl) {
    const h = moduleEl.querySelector('h1, h2, h3, h4, legend, [class*="title"], [class*="Title"]');
    if (h?.textContent && h.textContent.trim().length <= 24) {
      const m = matchHeading(h.textContent);
      if (m) return m;
    }
  }

  let cur: HTMLElement | null = element.parentElement;
  for (let d = 0; cur && cur !== document.body && d < 10; d += 1) {
    const h = cur.querySelector(':scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > [class*="title"], :scope > [class*="header"], :scope > [class*="Title"]');
    if (h?.textContent && h.textContent.trim().length <= 24) {
      const m = matchHeading(h.textContent);
      if (m) return m;
    }
    cur = cur.parentElement;
  }

  const elRect = element.getBoundingClientRect();
  let best: FormSectionKind | null = null;
  let bestDist = Infinity;
  const scanHeadingCandidates = (nodes: Iterable<HTMLElement>, requireShortLeaf: boolean) => {
    for (const node of nodes) {
      if (node.querySelector('input, textarea, select')) continue;
      if (requireShortLeaf && node.children.length > 2) continue;
      if (requireShortLeaf && (node.tagName === 'LABEL' || node.closest('label, [class*="form-item"], [class*="formItem"], [class*="field-item"], [class*="phoenix-form__item"], [class*="label" i]'))) {
        continue;
      }
      if (node.closest('nav, aside, button, [class*="step"], [class*="Step"], [class*="anchor"], [class*="menu"], [class*="sidebar"]')) {
        continue;
      }
      const txt = cleanText(node.textContent || '');
      if (!txt || txt.length < 2 || txt.length > (requireShortLeaf ? 12 : 20)) continue;
      const sec = matchHeading(txt);
      if (!sec) continue;
      const r = node.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.left <= elRect.left + 120 && r.top <= elRect.top + 8) {
        const dist = elRect.top - r.top;
        if (dist < bestDist) {
          bestDist = dist;
          best = sec;
        }
      }
    }
  };

  const headings = document.querySelectorAll<HTMLElement>('h1, h2, h3, h4, [class*="title"], [class*="Title"], [class*="header"], [class*="Header"]');
  scanHeadingCandidates(Array.from(headings), false);
  // 兜底：兼容 styled-components / CSS Modules 等哈希类名站点（如北森 cloud.italent.cn 的 sc-* 区块标题）
  if (!best) {
    const genericLeaves = document.querySelectorAll<HTMLElement>('div, span, p, strong, b');
    scanHeadingCandidates(Array.from(genericLeaves), true);
  }
  return best || 'other';
}

function classifyFieldType(
  el: HTMLElement,
  label: string,
  placeholder: string,
  section: FormSectionKind,
  kind: ControlKind,
  dateRole?: 'start' | 'end'
): { fieldType: FieldType; confidence: number } {
  if (section === 'education' && dateRole === 'start') return { fieldType: FieldType.EDUCATION_START_DATE, confidence: 0.95 };
  if (section === 'education' && dateRole === 'end') return { fieldType: FieldType.GRADUATION_DATE, confidence: 0.95 };
  if (section === 'experience' && dateRole === 'start') return { fieldType: FieldType.START_DATE, confidence: 0.95 };
  if (section === 'experience' && dateRole === 'end') return { fieldType: FieldType.END_DATE, confidence: 0.95 };
  if (section === 'projects' && dateRole === 'start') return { fieldType: FieldType.PROJECT_START_DATE, confidence: 0.95 };
  if (section === 'projects' && dateRole === 'end') return { fieldType: FieldType.PROJECT_END_DATE, confidence: 0.95 };
  let enrichedLabel = label;
  if (section === 'projects' && /^(职务|角色|职责|职位|描述|详情|项目描述|项目名称)$/.test(label)) {
    enrichedLabel = `${label} project-context 项目`;
  }
  if (section === 'awards') enrichedLabel = `${label} award-context 奖项`;

  const name = el.getAttribute('name') || el.getAttribute('data-form-field-name') || '';
  const id = el.id || el.getAttribute('data-form-field-id') || '';
  const type = kind === 'radio' ? 'radio' : (el.getAttribute('type') || kind);
  const autocomplete = el.getAttribute('autocomplete') || '';
  return FieldMatcher.matchFieldType(name, id, placeholder, enrichedLabel, type, autocomplete);
}

function isPrimaryCardField(section: FormSectionKind, label: string, fieldType: FieldType): boolean {
  if (section === 'education') {
    return fieldType === FieldType.SCHOOL || (/学校|院校|大学/.test(label) && !/类型|级别|地址/.test(label));
  }
  if (section === 'experience') {
    return fieldType === FieldType.COMPANY || (/公司|单位|企业|机构/.test(label) && !/规模|行业|性质|地址/.test(label));
  }
  if (section === 'projects') {
    return fieldType === FieldType.PROJECT_NAME || /项目名称|项目名|^项目$/.test(label);
  }
  if (section === 'awards') {
    return fieldType === FieldType.AWARD_NAME || /获奖项|获奖名称|奖项名称|荣誉名称|奖励名称|证书名称|^奖项$|^证书$/.test(label);
  }
  if (section === 'language') {
    return /^语言$|语种|外语/.test(label);
  }
  return false;
}

/**
 * 扫描整页表单，返回统一的「大区块 → 卡片 → 字段」结构。
 */
export function scanFormCards(): FormCard[] {
  const rawNodes: Omit<FormFieldNode, 'cardIndex' | 'cardKey'>[] = [];
  const coveredElements = new Set<Element>();
  let seq = 0;

  // 1) 原生 & ARIA 输入控件（含 Shadow DOM）
  const controls = querySelectorAllDeep<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
    'input:not([type="hidden"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]):not([type="password"]):not([type="search"]), textarea, select, [role="combobox"]'
  );

  for (const el of controls) {
    if (!isElementVisible(el) || ('disabled' in el && el.disabled)) continue;
    // 跳过顶部导航栏/站内搜索框（如 Moka 的 navbar-search-input）
    if (
      el.closest('header, nav, [class*="navbar" i], [class*="nav-bar" i], [class*="topbar" i]') ||
      /navbar-search|header-search/i.test(String(el.className || ''))
    ) {
      continue;
    }
    // 若 [role="combobox"] 外层 DIV 内部已有可见 <input>/<textarea>/<select>（如飞书 .atsx-select-selection > .atsx-select-search__field），
    // 只保留内层控件，避免同一字段被扫描两次导致卡片被错误切碎！
    if (
      el.tagName !== 'INPUT' &&
      el.tagName !== 'TEXTAREA' &&
      el.tagName !== 'SELECT' &&
      Array.from(el.querySelectorAll<HTMLElement>('input:not([type="hidden"]), textarea, select')).some(isElementVisible)
    ) {
      continue;
    }
    const ro = 'readOnly' in el && Boolean(el.readOnly);
    if (ro && !isSelectableReadOnly(el)) continue;

    coveredElements.add(el);
    const ids = FieldMatcher.extractIdentifiers(el);
    const label = cleanLabel(ids.labelText || el.getAttribute('aria-label') || '');
    const placeholder = (ids.placeholder || '').trim();
    const section = resolveSection(el);
    const rect = el.getBoundingClientRect();

    let kind: ControlKind = 'text';
    let datePart: 'year' | 'month' | undefined;
    if (/^(年|年份|yyyy)$/i.test(placeholder)) datePart = 'year';
    else if (/^(月|月份|mm)$/i.test(placeholder)) datePart = 'month';

    if (el.tagName === 'TEXTAREA') kind = 'textarea';
    else if (el.tagName === 'SELECT') kind = 'select';
    else if (
      el.type === 'date' ||
      el.type === 'month' ||
      Boolean(datePart) ||
      /起止时间|就读时间|开始时间|结束时间|入学时间|毕业时间|获奖时间|出生|日期/.test(label) ||
      el.closest('.el-date-editor, .ant-picker, .ud__picker, .atsx-picker, [class*="date-picker"], [class*="datePicker"]')
    ) {
      kind = 'date';
    } else if (
      ro ||
      el.getAttribute('role') === 'combobox' ||
      el.closest(
        '.phoenix-select, .ud__select, .atsx-select, .el-select, .ant-select, .arco-select, .t-select, .n-select, ' +
        '[class*="sd-Select" i], [class*="sd-Dropdown" i], [class*="select"]'
      )
    ) {
      kind = 'combobox';
    }

    // 处理同行成对的「起止时间」左右两个日期框
    let dateRole: 'start' | 'end' | undefined;
    if (kind === 'date') {
      if (/开始|入学|起始/.test(label)) dateRole = 'start';
      else if (/结束|毕业|离职/.test(label)) dateRole = 'end';
      else if (/起止时间|时间段|date\s*range/i.test(label)) {
        const rangeBox = el.closest<HTMLElement>(
          '[data-form-field-id="start_end_time"], [data-form-field-name="start_end_time"], [data-form-field-i18n-name="起止时间"], .ud-formily-item, .el-form-item, .ant-form-item'
        );
        if (rangeBox) {
          const pair = Array.from(rangeBox.querySelectorAll<HTMLElement>('input:not([type="hidden"])'))
            .filter(isElementVisible)
            .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
          const pos = pair.indexOf(el);
          if (pair.length >= 2 && pos === 0) dateRole = 'start';
          if (pair.length >= 2 && pos === 1) dateRole = 'end';
        }
      }
    }

    const value = readControlValue(el, kind);
    const { fieldType, confidence } = classifyFieldType(el, label, placeholder, section, kind, dateRole);

    rawNodes.push({
      id: `f-${++seq}`,
      section,
      sectionLabel: SECTION_LABELS[section],
      kind,
      element: el,
      label,
      placeholder,
      value,
      readOnly: ro,
      fieldType,
      confidence,
      dateRole,
      datePart,
      rect: { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
    });
  }

  // 2) 单选圆圈组（腾讯文档 / 问卷星 / ElementUI / AntD / 原生 radio）
  const radioContainers = Array.from(
    document.querySelectorAll<HTMLElement>(
      '[role="radiogroup"], .form-choice-radio, .form-choice, .el-radio-group, .ant-radio-group, .arco-radio-group, [class*="radio-group"], [class*="radioGroup"]'
    )
  );
  const nativeRadios = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="radio"]'));
  const byName = new Map<string, HTMLInputElement[]>();
  for (const r of nativeRadios) {
    const k = r.name || `anon-${r.parentElement?.className || ''}`;
    byName.set(k, [...(byName.get(k) || []), r]);
  }
  for (const group of byName.values()) {
    if (group.length < 2) continue;
    let p: HTMLElement | null = group[0].parentElement;
    for (let d = 0; p && d < 5; d += 1) {
      if (group.every(r => p!.contains(r))) {
        radioContainers.push(p);
        break;
      }
      p = p.parentElement;
    }
  }
  const seenRadioBoxes = new Set<HTMLElement>();
  for (const container of radioContainers) {
    if (seenRadioBoxes.has(container) || !isElementVisible(container)) continue;
    const options = Array.from(
      container.querySelectorAll<HTMLElement>(
        '[role="radio"], .form-choice-radio-option, .form-choice-option, .el-radio, .ant-radio-wrapper, .arco-radio, [class*="option-item"], [class*="choice-item"], label'
      )
    ).filter(el => {
      if (!isElementVisible(el)) return false;
      const txt = cleanText(el.textContent || '');
      return txt.length >= 1 && txt.length <= 24;
    });
    if (options.length < 2 || options.length > 12) continue;

    const qBox =
      container.closest<HTMLElement>('.question-main-content, .question, .el-form-item, .ant-form-item, [class*="form-item"], [class*="formItem"], section') ||
      container.parentElement;
    if (qBox && seenRadioBoxes.has(qBox)) continue;

    let label = '';
    if (qBox) {
      const h = qBox.querySelector<HTMLElement>('.question-title, .el-form-item__label, .ant-form-item-label, [class*="title"], [class*="label"], legend, h1, h2, h3, h4, p');
      if (h && !options.some(o => o.contains(h))) label = cleanLabel(h.textContent || '');
    }
    if (!label && qBox?.previousElementSibling) label = cleanLabel(qBox.previousElementSibling.textContent || '');
    if (!label && container.previousElementSibling) label = cleanLabel(container.previousElementSibling.textContent || '');
    if (!label) continue;

    seenRadioBoxes.add(container);
    if (qBox) seenRadioBoxes.add(qBox);

    const section = resolveSection(container);
    const rect = container.getBoundingClientRect();
    const value = readControlValue(container, 'radio', options);
    const { fieldType, confidence } = classifyFieldType(container, label, '', section, 'radio');

    rawNodes.push({
      id: `f-${++seq}`,
      section,
      sectionLabel: SECTION_LABELS[section],
      kind: 'radio',
      element: container,
      radioOptions: options,
      label,
      placeholder: '',
      value,
      readOnly: false,
      fieldType,
      confidence,
      rect: { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
    });
  }

  // 3) 无 <input> 的自定义日期控件（如腾讯文档 .question[data-type="date"]、飞书 .atsx-date-picker-period-month）
  const customDateQs = Array.from(document.querySelectorAll<HTMLElement>('.question[data-type="date"]'));
  for (const q of customDateQs) {
    const trigger = q.querySelector<HTMLElement>('.form-date-main') || q.querySelector<HTMLElement>('.form-date');
    if (!trigger || !isElementVisible(trigger) || coveredElements.has(trigger)) continue;
    const label = cleanLabel(q.querySelector('.question-title')?.textContent || '');
    if (!label) continue;
    const section = resolveSection(trigger);
    const rect = trigger.getBoundingClientRect();
    const value = readControlValue(trigger, 'date');
    const dateRole: 'start' | 'end' | undefined = /开始|入学/.test(label) ? 'start' : (/结束|毕业/.test(label) ? 'end' : undefined);
    const { fieldType, confidence } = classifyFieldType(trigger, label, '', section, 'date', dateRole);

    rawNodes.push({
      id: `f-${++seq}`,
      section,
      sectionLabel: SECTION_LABELS[section],
      kind: 'date',
      element: trigger,
      label,
      placeholder: '',
      value,
      readOnly: true,
      fieldType,
      confidence,
      dateRole,
      rect: { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
    });
  }

  // 飞书等无 <input> 的纯 div 年月范围选择器（.atsx-date-picker-period-month）
  const feishuPeriodPickers = Array.from(
    document.querySelectorAll<HTMLElement>('.atsx-date-picker-period-month, .atsx-date-picker')
  );
  const seenPeriodPickers = new Set<Element>();
  for (const picker of feishuPeriodPickers) {
    if (seenPeriodPickers.has(picker) || !isElementVisible(picker)) continue;
    // 仅当 Pass 1 已经成功采集了内部的可见 <input> 时才跳过，避免隐藏 0x0 input 导致漏扫
    if (Array.from(picker.querySelectorAll<HTMLElement>('input:not([type="hidden"])')).some(el => coveredElements.has(el))) {
      continue;
    }
    seenPeriodPickers.add(picker);
    const halves = Array.from(picker.querySelectorAll<HTMLElement>('.atsx-date-picker-period-month-label')).filter(isElementVisible);
    const targets = halves.length > 0 ? halves : [picker];
    const formItem = picker.closest<HTMLElement>('[data-form-field-id], [data-form-field-name], .ud-formily-item, [class*="form-item"], [class*="formItem"]');
    const label = cleanLabel(
      formItem?.getAttribute('data-form-field-i18n-name') ||
      formItem?.querySelector('.ud-formily-item-label, .atsx-form-item-label, .ant-form-item-label, .el-form-item__label, label')?.textContent ||
      '起止时间'
    );
    const section = resolveSection(picker);

    targets.forEach((half, idx) => {
      const rect = half.getBoundingClientRect();
      const val = cleanText(half.textContent || '').replace(/\s*-\s*/g, '-');
      const value = isPlaceholderLike(val) ? '' : val;
      const dateRole: 'start' | 'end' = targets.length >= 2 ? (idx === 0 ? 'start' : 'end') : (/结束|毕业/.test(label) ? 'end' : 'start');
      const { fieldType, confidence } = classifyFieldType(half, label, '', section, 'date', dateRole);
      rawNodes.push({
        id: `f-${++seq}`,
        section,
        sectionLabel: SECTION_LABELS[section],
        kind: 'date',
        element: half,
        label,
        placeholder: '',
        value,
        readOnly: true,
        fieldType,
        confidence,
        dateRole,
        rect: { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
      });
    });
  }

  // 按视觉阅读顺序排序（14px 视为同一行，同行从左到右）
  rawNodes.sort((a, b) => (Math.abs(a.rect.top - b.rect.top) <= 14 ? a.rect.left - b.rect.left : a.rect.top - b.rect.top));

  // 同行拆分的年月日期控件处理：
  // 1) 4 框「年 / 月 - 年 / 月」（如 Moka 教育/实习/项目的就读时间/起止时间）
  // 2) 2 框「年 / 月」（如 Moka 毕业时间 / 获奖时间 / 年龄）
  for (let i = 0; i < rawNodes.length; i += 1) {
    const a = rawNodes[i];
    if (a.kind !== 'date') continue;
    const rowGroup = [a];
    while (
      i + rowGroup.length < rawNodes.length &&
      rawNodes[i + rowGroup.length].section === a.section &&
      rawNodes[i + rowGroup.length].kind === 'date' &&
      Math.abs(rawNodes[i + rowGroup.length].rect.top - a.rect.top) <= 18
    ) {
      rowGroup.push(rawNodes[i + rowGroup.length]);
    }
    if (rowGroup.length === 4 && rowGroup[0].datePart === 'year' && rowGroup[2].datePart === 'year') {
      rowGroup[0].dateRole = 'start';
      rowGroup[1].dateRole = 'start';
      rowGroup[2].dateRole = 'end';
      rowGroup[3].dateRole = 'end';
      for (const n of rowGroup) {
        const { fieldType, confidence } = classifyFieldType(n.element, n.label || '起止时间', n.placeholder, n.section, 'date', n.dateRole);
        n.fieldType = fieldType;
        n.confidence = confidence;
      }
      i += 3;
    } else if (rowGroup.length === 2 && a.label && a.label === rowGroup[1].label && !a.dateRole && !rowGroup[1].dateRole) {
      if (!a.datePart) a.datePart = 'year';
      if (!rowGroup[1].datePart) rowGroup[1].datePart = 'month';
      i += 1;
    }
  }

  // 按「大区块 → 卡片」切分
  const cards: FormCard[] = [];
  const activeCardBySection = new Map<FormSectionKind, FormCard>();
  const labelsInCard = new Map<FormCard, Set<string>>();
  const cardCountBySection = new Map<FormSectionKind, number>();

  const openNewCard = (section: FormSectionKind, initialKey = ''): FormCard => {
    const idx = cardCountBySection.get(section) ?? 0;
    cardCountBySection.set(section, idx + 1);
    const card: FormCard = {
      section,
      sectionLabel: SECTION_LABELS[section],
      index: idx,
      key: initialKey,
      fields: [],
    };
    cards.push(card);
    activeCardBySection.set(section, card);
    labelsInCard.set(card, new Set());
    return card;
  };

  for (const node of rawNodes) {
    let card = activeCardBySection.get(node.section);
    const isPrimary = isPrimaryCardField(node.section, node.label, node.fieldType);
    const dedupTag = `${node.label || node.id}${node.dateRole ? `:${node.dateRole}` : ''}${node.datePart ? `:${node.datePart}` : ''}`;

    if (!card) {
      card = openNewCard(node.section, isPrimary ? node.value : '');
    } else if (REPEATABLE_SECTIONS.has(node.section)) {
      const seen = labelsInCard.get(card)!;
      const cardHasPrimary = card.fields.some(f => isPrimaryCardField(node.section, f.label, f.fieldType));
      if ((isPrimary && cardHasPrimary) || (node.label && seen.has(dedupTag))) {
        card = openNewCard(node.section, isPrimary ? node.value : '');
      }
    }

    if (isPrimary && node.value && !card.key) {
      card.key = node.value;
    }
    if (node.label) {
      labelsInCard.get(card)!.add(dedupTag);
    }

    const fullNode: FormFieldNode = {
      ...node,
      cardIndex: card.index,
      cardKey: card.key,
    };
    card.fields.push(fullNode);
  }

  // 把同一张卡片里滞后发现的 card.key（如学校在后、学历在前）回填到同卡所有字段
  for (const card of cards) {
    if (!card.key) {
      const primary = card.fields.find(f => isPrimaryCardField(card.section, f.label, f.fieldType) && f.value);
      if (primary) card.key = primary.value;
    }
    for (const f of card.fields) {
      f.cardKey = card.key;
    }
  }

  return cards;
}

const SECTION_ADD_KEYWORDS: Partial<Record<FormSectionKind, RegExp>> = {
  education: /教育|学历/,
  experience: /实习|工作/,
  projects: /项目/,
  awards: /奖项|荣誉|获奖/,
};

function findAddButtonForSection(section: FormSectionKind, allCards: FormCard[]): HTMLElement | null {
  const secCards = allCards.filter(c => c.section === section && c.fields.length > 0);
  if (secCards.length === 0) return null;

  const firstCardTop = Math.min(...secCards[0].fields.map(f => f.rect.top));
  const lastCard = secCards[secCards.length - 1];
  const lastCardBottom = Math.max(...lastCard.fields.map(f => f.rect.top + f.rect.height));
  const prevOtherBottoms = allCards
    .filter(c => c.section !== section && c.fields.length > 0)
    .map(c => Math.max(...c.fields.map(f => f.rect.top + f.rect.height)))
    .filter(bot => bot < firstCardTop + 10);
  const prevSectionBottom = prevOtherBottoms.length > 0 ? Math.max(...prevOtherBottoms) : 0;
  const nextOtherTops = allCards
    .filter(c => c.section !== section && c.fields.length > 0)
    .map(c => Math.min(...c.fields.map(f => f.rect.top)))
    .filter(top => top > lastCardBottom - 10);
  const nextSectionTop = nextOtherTops.length > 0 ? Math.min(...nextOtherTops) : Infinity;

  const secKw = SECTION_ADD_KEYWORDS[section];
  const candidates = Array.from(
    document.querySelectorAll<HTMLElement>('button, a, [role="button"], span, div')
  ).filter(el => {
    if (!isElementVisible(el)) return false;
    if (el.children.length > 3) return false;
    if (el.querySelector('input, textarea, select')) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 24 || r.width > 280 || r.height < 16 || r.height > 60) return false;
    const txt = cleanText(el.textContent || '');
    if (!txt || txt.length > 16) return false;
    // 严格排除上传简历/添加文件/附件类按钮
    if (/文件|附件|简历|上传|图片|头像|链接|作品/.test(txt)) return false;
    return /^[+＋]?\s*(添加|新增|增加|继续添加|add)/i.test(txt);
  });

  // 去掉包含更内层匹配按钮的外层 div，优先点最贴近文字的可点击节点
  const leafCandidates = candidates.filter(c => !candidates.some(other => other !== c && c.contains(other)));

  // 1) 优先匹配带区块名称的明确按钮（如「+ 添加教育经历」「新增项目经历」），覆盖标题栏与底部
  if (secKw) {
    const explicit = leafCandidates.find(el => {
      const txt = cleanText(el.textContent || '');
      const r = el.getBoundingClientRect();
      return secKw.test(txt) && r.top >= Math.max(0, prevSectionBottom - 20) && r.top <= nextSectionTop - 20;
    });
    if (explicit) return explicit;
  }

  // 2) 匹配本区块标题栏右侧的「+ 添加」（如 Moka 教育背景 / 项目经验 标题行右侧）
  const headerAdd = leafCandidates
    .filter(el => {
      const txt = cleanText(el.textContent || '');
      if (!/^[+＋]?\s*(添加|新增|继续添加|添加一条|新增一条|添加更多|add)$/i.test(txt)) return false;
      const r = el.getBoundingClientRect();
      return r.top >= Math.max(prevSectionBottom, firstCardTop - 220) && r.top <= firstCardTop + 12;
    })
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
  if (headerAdd[0]) return headerAdd[0];

  // 3) 其次匹配位于本区块最后一张卡片正下方、且严格早于下一个区块标题的通用「+ 添加 / + 新增」按钮
  const generic = leafCandidates
    .filter(el => {
      const txt = cleanText(el.textContent || '');
      if (!/^[+＋]?\s*(添加|新增|继续添加|添加一条|新增一条|添加更多|add)$/i.test(txt)) return false;
      const r = el.getBoundingClientRect();
      return r.top >= lastCardBottom - 24 && r.top <= Math.min(nextSectionTop - 48, lastCardBottom + 240);
    })
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);

  return generic[0] || null;
}

/**
 * 自动补齐可重复大项（教育/实习/项目/奖项）的卡片数量：
 * 若页面当前卡片数少于资料中的记录数，自动点击对应区块的「+ 添加」按钮并校验数量确实增长，直到数量一致或达到上限。
 */
export async function ensureSectionCardCounts(
  profile: UserProfile,
  sectionFilter: 'all' | 'personal' | 'education' | 'experience' | 'projects' | 'awards' = 'all'
): Promise<number> {
  const allTargets: Array<{ section: FormSectionKind; desired: number }> = [
    { section: 'education', desired: Math.min(profile.education?.length || 0, 8) },
    { section: 'experience', desired: Math.min(profile.experience?.length || 0, 8) },
    { section: 'projects', desired: Math.min(profile.projects?.length || 0, 8) },
    { section: 'awards', desired: Math.min(profile.awards?.length || 0, 8) },
  ];
  const targets = allTargets.filter(t => sectionFilter === 'all' || sectionFilter === t.section);

  let totalAdded = 0;
  for (const { section, desired } of targets) {
    if (desired <= 1) continue;
    for (let step = 0; step < 6; step += 1) {
      const cards = scanFormCards();
      const currentCount = cards.filter(c => c.section === section).length;
      if (currentCount === 0 || currentCount >= desired) break;

      const addBtn = findAddButtonForSection(section, cards);
      if (!addBtn) break;

      addBtn.scrollIntoView({ block: 'center', inline: 'nearest' });
      await wait(60);
      fireClickWithReact(addBtn);
      await wait(350);

      const afterCount = scanFormCards().filter(c => c.section === section).length;
      if (afterCount <= currentCount) break;
      totalAdded += afterCount - currentCount;
    }
  }
  return totalAdded;
}

/** 整卡绑定：为一张卡片挑选唯一对应的 UserProfile 记录下标，杜绝跨卡错位 */
export function bindCardRecordIndex(
  card: FormCard,
  profile: UserProfile,
  usedIndices: Set<number>
): number {
  const list =
    card.section === 'education' ? profile.education :
    card.section === 'experience' ? profile.experience :
    card.section === 'projects' ? profile.projects :
    card.section === 'awards' ? profile.awards :
    [];
  if (list.length === 0) return 0;

  // 1) 若卡片已有已填的主标识（学校 / 公司 / 项目名 / 获奖项），优先按名称精准匹配
  const keyNorm = norm(card.key);
  if (keyNorm) {
    const matched = list.findIndex((item, idx) => {
      if (usedIndices.has(idx)) return false;
      const name = norm(
        (item as { school?: string; company?: string; name?: string }).school ||
        (item as { company?: string }).company ||
        (item as { name?: string }).name ||
        ''
      );
      return Boolean(name && (name === keyNorm || name.includes(keyNorm) || keyNorm.includes(name)));
    });
    if (matched >= 0) {
      usedIndices.add(matched);
      return matched;
    }
  }

  // 2) 若卡片内已有描述文本，尝试通过描述前缀匹配对应项目/实习（如第 3 段项目名称为空但描述已填）
  const descField = card.fields.find(f => f.value.length >= 8 && /描述|职责|内容/.test(f.label));
  if (descField) {
    const descNorm = norm(descField.value).slice(0, 24);
    const matched = list.findIndex((item, idx) => {
      if (usedIndices.has(idx)) return false;
      const d = norm((item as { description?: string }).description || '');
      const n = norm((item as { name?: string }).name || '');
      return Boolean((d && d.includes(descNorm.slice(0, 12))) || (n && descNorm.includes(n)));
    });
    if (matched >= 0) {
      usedIndices.add(matched);
      return matched;
    }
  }

  // 3) 按卡片顺序优先取 card.index，若已被占用则顺延取第一条未使用的记录
  if (card.index < list.length && !usedIndices.has(card.index)) {
    usedIndices.add(card.index);
    return card.index;
  }
  const firstUnused = list.findIndex((_, idx) => !usedIndices.has(idx));
  if (firstUnused >= 0) {
    usedIndices.add(firstUnused);
    return firstUnused;
  }
  // 资料里的所有记录都已分配给前面的卡片，多余空白卡片返回 -1 跳过，绝不把同一条经历重复填 5 遍！
  return -1;
}

/**
 * DOM 变化差分（Mutation Diff）：
 * 执行交互动作（点击或输入关键词）前快照页面可见浮层 + 启动 MutationObserver，
 * 返回动作后新出现或新显现的浮层容器（优先精确命中 aria-controls / aria-owns，其次取 fixed/absolute 浮层）。
 */
export async function capturePopupAfterAction(
  trigger: HTMLElement,
  action: () => void | Promise<void>,
  waitMs = 280
): Promise<HTMLElement | null> {
  const isFloatingCandidate = (el: HTMLElement): boolean => {
    if (el === document.body || el === document.documentElement) return false;
    if (el === trigger || el.contains(trigger)) return false;
    const s = window.getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    if (r.width < 48 || r.height < 36 || r.width > window.innerWidth * 0.95) return false;
    const isFloatingPos = s.position === 'fixed' || s.position === 'absolute';
    // 允许像 Moka Sugar Design 一样把 position:fixed/absolute 的下拉浮层挂在容器内部（只要浮层本身不包含 trigger 输入框）
    if (trigger.contains(el)) {
      const innerInp = trigger.querySelector('input, textarea');
      if (!isFloatingPos || (innerInp && el.contains(innerInp))) return false;
    }
    const role = (el.getAttribute('role') || '').toLowerCase();
    const cls = String(el.className || '');
    const isPopupSemantic =
      role === 'listbox' || role === 'menu' || role === 'tree' || role === 'dialog' || role === 'grid' ||
      /(dropdown|popup|popover|picker-panel|picker-dropdown|calendar|select-menu|cascader-menus)/i.test(cls);
    return isFloatingPos || isPopupSemantic;
  };

  const beforeVisible = new Set<HTMLElement>();
  for (const el of Array.from(document.body.querySelectorAll<HTMLElement>('div, ul, section, [role="listbox"], [role="menu"], [role="tree"]'))) {
    if (isFloatingCandidate(el)) beforeVisible.add(el);
  }

  const newlyTouched = new Set<HTMLElement>();
  const collectAdded = (node: HTMLElement) => {
    newlyTouched.add(node);
    for (const child of Array.from(node.querySelectorAll<HTMLElement>('div, ul, section, [role="listbox"], [role="menu"], [role="tree"]'))) {
      newlyTouched.add(child);
    }
  };
  const observer = new MutationObserver((mutations) => {
    for (const m of mutations) {
      if (m.type === 'childList') {
        for (const n of Array.from(m.addedNodes)) {
          if (n instanceof HTMLElement) collectAdded(n);
        }
      } else if (m.type === 'attributes' && m.target instanceof HTMLElement) {
        newlyTouched.add(m.target);
      }
    }
  });
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['style', 'class', 'hidden', 'aria-hidden'],
  });

  await action();
  await wait(waitMs);
  observer.disconnect();

  const ariaHolder = trigger.matches('[aria-controls], [aria-owns]')
    ? trigger
    : trigger.querySelector<HTMLElement>('[aria-controls], [aria-owns]');
  const ctrlId = ariaHolder?.getAttribute('aria-controls') || ariaHolder?.getAttribute('aria-owns') || '';
  if (ctrlId) {
    const controlled = document.getElementById(ctrlId);
    if (controlled && isElementVisible(controlled)) {
      const r = controlled.getBoundingClientRect();
      if (r.width >= 60 && r.height >= 28) return controlled;
    }
  }

  const candidates: HTMLElement[] = [];
  for (const el of newlyTouched) {
    if (el.isConnected && isFloatingCandidate(el) && !beforeVisible.has(el)) {
      candidates.push(el);
    }
  }

  if (candidates.length === 0) {
    for (const el of Array.from(document.body.querySelectorAll<HTMLElement>('div, ul, section, [role="listbox"], [role="menu"], [role="tree"]'))) {
      if (isFloatingCandidate(el) && !beforeVisible.has(el)) {
        candidates.push(el);
      }
    }
  }

  if (candidates.length === 0) return null;
  const topLevel = candidates.filter(c => !candidates.some(other => other !== c && other.contains(c)));
  const withText = topLevel.filter(c => cleanText(c.textContent || '').length > 0);
  return (withText.pop() || topLevel.pop() || null);
}

export async function openAndCapturePopup(trigger: HTMLElement): Promise<HTMLElement | null> {
  const innerInput = trigger instanceof HTMLInputElement
    ? trigger
    : trigger.querySelector<HTMLInputElement>('input:not([type="hidden"])');
  const first = await capturePopupAfterAction(trigger, async () => {
    trigger.scrollIntoView({ block: 'center', inline: 'nearest' });
    await wait(60);
    innerInput?.focus();
    trigger.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
    trigger.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    trigger.click();
  });
  if (first) return first;
  if (innerInput && innerInput !== trigger) {
    return await capturePopupAfterAction(innerInput, async () => {
      innerInput.focus();
      innerInput.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      innerInput.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
      innerInput.click();
    });
  }
  return null;
}

function optionAliases(value: string): string[] {
  const v = norm(value);
  const out = new Set<string>([v]);
  for (const group of [...Object.values(GENDER_OPTIONS), ...Object.values(DEGREE_OPTIONS)]) {
    if (group.some(g => norm(g) === v || (norm(g) && v.includes(norm(g))))) {
      group.forEach(g => out.add(norm(g)));
    }
  }
  return Array.from(out).filter(Boolean);
}

/** 在 Mutation Diff 捕获的下拉浮层内按文本匹配点选选项 */
export async function pickFromPopup(popup: HTMLElement, value: string): Promise<boolean> {
  const aliases = optionAliases(value);
  if (aliases.length === 0) return false;

  const semanticItems = Array.from(
    popup.querySelectorAll<HTMLElement>('li, [role="option"], [role="treeitem"], [class*="dropdown-menu-item"], [class*="select-item-option"]')
  ).filter(el => {
    if (!isElementVisible(el)) return false;
    if (el.children.length > 8) return false;
    const r = el.getBoundingClientRect();
    const txt = cleanText(el.textContent || '');
    return r.height >= 16 && r.height <= 64 && txt.length >= 1 && txt.length <= 64;
  });

  const genericItems = Array.from(popup.querySelectorAll<HTMLElement>('button, a, div, span')).filter(el => {
    if (!isElementVisible(el)) return false;
    if (el.children.length > 3) return false;
    const r = el.getBoundingClientRect();
    const txt = cleanText(el.textContent || '');
    return r.height >= 16 && r.height <= 64 && txt.length >= 1 && txt.length <= 48;
  });

  const items = semanticItems.length > 0 ? [...semanticItems, ...genericItems] : genericItems;
  const pickDeepest = (list: HTMLElement[]): HTMLElement | undefined => {
    if (list.length <= 1) return list[0];
    // 优先选叶子/最内层节点（例如 Moka 的 option-label），点击后事件会沿冒泡链命中任意外层 React onClick 容器
    const sorted = [...list].sort((a, b) => {
      if (a.contains(b)) return 1;
      if (b.contains(a)) return -1;
      return a.children.length - b.children.length;
    });
    return sorted[0];
  };

  // 1) 精确匹配（含同义词，如 硕士 ↔ 硕士研究生）
  const exactMatches = items.filter(el => aliases.includes(norm(el.textContent || '')));
  let hit = pickDeepest(exactMatches);
  // 2) 包含匹配（优先匹配更短/更贴近选项本身的叶子节点）
  if (!hit) {
    const partial = items.filter(el => {
      const t = norm(el.textContent || '');
      return aliases.some(a => a.length >= 2 && t.length >= 2 && (t.includes(a) || a.includes(t)));
    });
    partial.sort((a, b) => {
      const lenDiff = (a.textContent || '').length - (b.textContent || '').length;
      if (lenDiff !== 0) return lenDiff;
      if (a.contains(b)) return 1;
      if (b.contains(a)) return -1;
      return a.children.length - b.children.length;
    });
    hit = partial[0];
  }
  if (!hit) return false;

  fireClickWithReact(hit);
  await wait(120);
  return true;
}

function fireClickWithReact(el: HTMLElement): void {
  el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
  el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
  el.click();
  const reactKey = Object.keys(el).find(k => k.startsWith('__reactEventHandlers$') || k.startsWith('__reactProps$'));
  const handlers = reactKey ? (el as unknown as Record<string, { onClick?: (e: unknown) => void }>)[reactKey] : null;
  if (typeof handlers?.onClick === 'function') {
    handlers.onClick({
      target: el,
      currentTarget: el,
      type: 'click',
      nativeEvent: new MouseEvent('click'),
      bubbles: true,
      cancelable: true,
      preventDefault: () => {},
      stopPropagation: () => {},
      isDefaultPrevented: () => false,
      isPropagationStopped: () => false,
      persist: () => {},
    });
  }
}

/**
 * 通用清除自定义下拉/日期控件的 ⊗ 图标：
 * 1. 兼容 React/Vue 的异步 onMouseEnter（先触发 pointer/mouse 悬停事件并等待渲染，用 MutationObserver 捕获新出现的右侧 ⊗ SVG 图标）
 * 2. 兼容纯 CSS :hover 隐藏的清除图标（JS 无法激活 CSS :hover，因此对语义明确的 clear 元素即使 display:none/opacity:0 也直接触发点击）
 */
export async function tryClickRightEdgeClearIcon(control: HTMLElement): Promise<boolean> {
  const innerBox = control.closest<HTMLElement>(
    '.ud__select, .atsx-select, .ud__picker, .atsx-picker, .el-select, .el-date-editor, ' +
    '.ant-select, .ant-picker, .arco-select, .arco-picker, ' +
    '[class*="sd-Select-container"], [class*="sd-Input-container"], [class*="select"], [class*="picker"], [class*="date"]'
  ) || control.parentElement;
  if (!innerBox) return false;

  // 若处于水平成对的「起止时间」范围框内，悬停事件与清除图标通常挂在更外层的紧凑范围容器上（高度 <= 64px 且宽度不超过 2.5 倍）
  const innerRect = innerBox.getBoundingClientRect();
  let box: HTMLElement = innerBox;
  let up: HTMLElement | null = innerBox.parentElement;
  for (let d = 0; up && d < 3 && up !== document.body; d += 1) {
    const ur = up.getBoundingClientRect();
    if (
      ur.height > 0 &&
      ur.height <= 64 &&
      ur.width >= innerRect.width &&
      ur.width <= Math.max(innerRect.width * 2.5, 420)
    ) {
      box = up;
    } else {
      break;
    }
    up = up.parentElement;
  }

  const br = box.getBoundingClientRect();
  if (br.width < 40 || br.height === 0 || br.height > 120) return false;

  const addedDuringHover = new Set<HTMLElement>();
  const obs = new MutationObserver((mutations) => {
    for (const m of mutations) {
      // 只记录悬停后「真正新插入的子节点」，绝不把 box 自身的 class 变化当成新图标，避免误点内部下拉箭头
      if (m.type === 'childList') {
        for (const n of Array.from(m.addedNodes)) {
          if (n instanceof HTMLElement && n !== box) addedDuringHover.add(n);
        }
      }
    }
  });
  obs.observe(box, { childList: true, subtree: true });

  // 触发悬停事件链（覆盖外层范围容器、内层控件框与元素自身）
  for (const target of Array.from(new Set([box, innerBox, control]))) {
    target.dispatchEvent(new PointerEvent('pointerover', { bubbles: true }));
    target.dispatchEvent(new PointerEvent('pointerenter', { bubbles: false }));
    target.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    target.dispatchEvent(new MouseEvent('mouseenter', { bubbles: false }));
  }
  await wait(60);
  obs.disconnect();

  const invokeReactClear = (node: HTMLElement): boolean => {
    const reactKey = Object.keys(node).find(k => k.startsWith('__reactProps$') || k.startsWith('__reactEventHandlers$'));
    const handlers = reactKey ? (node as unknown as Record<string, { onMouseDown?: (e: unknown) => void; onClick?: (e: unknown) => void }>)[reactKey] : null;
    if (!handlers) return false;
    const makeEvt = (type: string) => ({
      target: node,
      currentTarget: node,
      type,
      nativeEvent: new MouseEvent(type),
      bubbles: true,
      cancelable: true,
      preventDefault: () => {},
      stopPropagation: () => {},
      isDefaultPrevented: () => false,
      isPropagationStopped: () => true,
      persist: () => {},
    });
    let called = false;
    if (typeof handlers.onMouseDown === 'function') {
      handlers.onMouseDown(makeEvt('mousedown'));
      called = true;
    }
    if (typeof handlers.onClick === 'function') {
      handlers.onClick(makeEvt('click'));
      called = true;
    }
    return called;
  };

  const clickClearQuietly = async (el: HTMLElement): Promise<boolean> => {
    // 兼容同时监听 onMouseDown（如 rc-select v10+ / 飞书地区树选择器）与 onClick（如 AntD v3）的清除按钮：
    // 先派发 mousedown；若 onMouseDown 已清掉值或移除了清除图标，则不再补 click，避免把下拉框重新点开。
    const innerTarget = el.querySelector<HTMLElement>('i, button') || el;
    innerTarget.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
    await wait(30);
    if (!el.isConnected || !readControlValue(control)) {
      await wait(20);
      return true;
    }
    innerTarget.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    innerTarget.click();
    await wait(40);
    if (el.isConnected && readControlValue(control)) {
      // 兜底：若 DOM 事件未触发 React 合成事件（如 CSS pointer-events/事件代理差异），直接调用清除节点上的 React handler
      if (!invokeReactClear(el)) {
        invokeReactClear(innerTarget);
      }
      await wait(40);
    }
    return true;
  };

  // 1) 优先点悬停后「新插入」到右侧边缘的小图标（排除下拉箭头/日历图标）
  for (const node of addedDuringHover) {
    if (!node.isConnected) continue;
    const candidate = node.matches('button, span, i, a') ? node : node.querySelector<HTMLElement>('button, span, i, a, svg');
    const target = candidate instanceof SVGElement ? (candidate.parentElement as HTMLElement | null) : candidate;
    if (!target || target === box || !isElementVisible(target)) continue;
    const cls = `${target.className || ''} ${target.querySelector('svg')?.getAttribute('data-icon') || ''}`;
    if (/(arrow|caret|chevron|down|up|expand|calendar|select-selection)/i.test(cls)) continue;
    const r = target.getBoundingClientRect();
    if (r.width > 0 && r.width <= 32 && r.height <= 32 && r.left >= br.right - 48) {
      return await clickClearQuietly(target);
    }
  }

  // 2) 语义明确的清除按钮（严格排除外层 allow-clear / clearable 容器以及包含 input 的元素，绝不误点下拉框本身）
  const explicit = Array.from(
    box.querySelectorAll<HTMLElement>(
      '[data-cy="clear"], [class*="selection__clear" i], [class*="__clear" i], [class*="clear-icon" i], ' +
      '[class*="clear-btn" i], [class*="clearBtn" i], [class*="iconclear" i], [class*="input-clear" i], ' +
      '[class*="select-clear" i], [class*="-clear-" i], [data-icon*="Close" i], [data-icon*="Clear" i], ' +
      '[aria-label*="清除"], [aria-label*="清空"], [aria-label*="clear" i], [title*="清除"], [title*="清空"]'
    )
  ).find(el =>
    el !== box &&
    !el.querySelector('input, textarea, select') &&
    !/(allow-clear|clearable)/i.test(String(el.className || ''))
  );
  if (explicit) {
    const clickTarget = explicit instanceof SVGElement ? (explicit.parentElement as HTMLElement | null) || explicit : explicit;
    return await clickClearQuietly(clickTarget);
  }

  return false;
}
