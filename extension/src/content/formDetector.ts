import type { DetectedField } from '../shared/types';
import { FieldType } from '../shared/types';
import { FieldMatcher } from '../utils/fieldMatcher';

export interface UnmatchedField {
  element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  identifiers: ReturnType<typeof FieldMatcher.extractIdentifiers>;
}

export function querySelectorAllDeep<T extends Element>(
  selector: string,
  root: Document | ShadowRoot = document
): T[] {
  const results: T[] = Array.from(root.querySelectorAll<T>(selector));
  const all = root.querySelectorAll('*');
  for (const node of Array.from(all)) {
    const shadow = (node as HTMLElement).shadowRoot;
    if (shadow) {
      results.push(...querySelectorAllDeep<T>(selector, shadow));
    }
  }
  return results;
}

export function isElementVisible(element: HTMLElement): boolean {
  const style = window.getComputedStyle(element);
  if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
    return false;
  }
  const rect = element.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
}

export function isSelectableReadOnly(element: HTMLElement): boolean {
  if (element.getAttribute('role') === 'combobox' || element.hasAttribute('aria-haspopup')) {
    return true;
  }
  const placeholder = (element.getAttribute('placeholder') || '').trim();
  if (/请选择|选择|select|出生|日期|年月/i.test(placeholder)) {
    return true;
  }
  return Boolean(
    element.closest(
      '.ud__select, .el-select, .ant-select, .arco-select, .t-select, .n-select, ' +
      '.el-cascader, .el-date-editor, .ant-picker, ' +
      '[class*="sd-Dropdown-container"], [class*="sd-picker"], [class*="select"], [class*="picker"], [class*="cascader"]'
    )
  );
}

export class FormDetector {
  private observer: MutationObserver | null = null;
  private detectedFields: DetectedField[] = [];
  private unmatchedFields: UnmatchedField[] = [];

  // 检测页面中的所有表单字段（支持 Shadow DOM 与 ElementUI/AntD 自定义下拉框）
  detectFields(): DetectedField[] {
    this.detectedFields = [];
    this.unmatchedFields = [];

    // 查找所有输入元素
    const inputs = querySelectorAllDeep<HTMLInputElement>(
      'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"])'
    );
    const textareas = querySelectorAllDeep<HTMLTextAreaElement>('textarea');
    const selects = querySelectorAllDeep<HTMLSelectElement>('select');

    // 处理 input 元素
    inputs.forEach((input) => {
      this.analyzeElement(input);
    });

    // 处理 textarea 元素
    textareas.forEach((textarea) => {
      this.analyzeElement(textarea);
    });

    // 处理 select 元素
    selects.forEach((select) => {
      this.analyzeElement(select);
    });

    console.log(`Detected ${this.detectedFields.length} form fields, ${this.unmatchedFields.length} unmatched`);
    return this.detectedFields;
  }

  // 分析单个元素
  private analyzeElement(
    element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
  ): void {
    // 跳过不可见或禁用的元素
    if (
      !isElementVisible(element) ||
      element.disabled ||
      ('readOnly' in element && element.readOnly && !isSelectableReadOnly(element))
    ) {
      return;
    }

    // 提取元素标识符
    const identifiers = FieldMatcher.extractIdentifiers(element);

    // 匹配字段类型
    const { fieldType, confidence } = FieldMatcher.matchFieldType(
      identifiers.name,
      identifiers.id,
      identifiers.placeholder,
      identifiers.labelText,
      identifiers.type,
      identifiers.autocomplete
    );

    if (confidence >= 0.5 && fieldType !== FieldType.UNKNOWN) {
      this.detectedFields.push({
        element,
        fieldType,
        confidence,
        value: element.value
      });
    } else {
      this.unmatchedFields.push({ element, identifiers });
    }
  }

  // 开始监听DOM变化
  startObserving(callback: (fields: DetectedField[]) => void): void {
    if (this.observer) {
      return;
    }

    this.observer = new MutationObserver((mutations) => {
      let shouldRedetect = false;

      for (const mutation of mutations) {
        // 检查是否添加了新的表单元素
        if (mutation.addedNodes.length > 0) {
          for (const node of Array.from(mutation.addedNodes)) {
            if (node.nodeType === Node.ELEMENT_NODE) {
              const element = node as Element;
              if (
                element.tagName === 'INPUT' ||
                element.tagName === 'TEXTAREA' ||
                element.tagName === 'SELECT' ||
                element.querySelector('input, textarea, select')
              ) {
                shouldRedetect = true;
                break;
              }
            }
          }
        }

        if (shouldRedetect) break;
      }

      if (shouldRedetect) {
        const fields = this.detectFields();
        callback(fields);
      }
    });

    this.observer.observe(document.body, {
      childList: true,
      subtree: true
    });

    console.log('Started observing DOM changes');
  }

  // 停止监听
  stopObserving(): void {
    if (this.observer) {
      this.observer.disconnect();
      this.observer = null;
      console.log('Stopped observing DOM changes');
    }
  }

  // 获取已检测的字段
  getDetectedFields(): DetectedField[] {
    return this.detectedFields;
  }

  // 获取未匹配的字段（供 LLM 语义匹配使用）
  getUnmatchedFields(): UnmatchedField[] {
    return this.unmatchedFields;
  }

  // 根据字段类型查找元素
  findFieldsByType(fieldType: FieldType): DetectedField[] {
    return this.detectedFields.filter((field) => field.fieldType === fieldType);
  }

  // 查找文件上传控件
  findFileInputs(): HTMLInputElement[] {
    const fileInputs = Array.from(
      querySelectorAllDeep<HTMLInputElement>('input[type="file"]')
    );
    const hasResumeFileQuestion = Array.from(
      document.querySelectorAll<HTMLElement>('.question[data-type="file"] .question-title')
    ).some(el => /简历|resume|cv|附件/i.test(el.textContent || ''));

    return fileInputs.filter((input) => {
      const identifiers = FieldMatcher.extractIdentifiers(input);
      const qTitle = input.closest('.question')?.querySelector('.question-title')?.textContent || '';
      const searchText =
        `${identifiers.name} ${identifiers.id} ${identifiers.placeholder} ${identifiers.labelText} ${qTitle}`.toLowerCase();

      if (/简历|resume|cv|附件|attach/i.test(searchText)) return true;
      // 腾讯文档等收集表常在 body 末尾放唯一隐藏 <input type="file">
      return hasResumeFileQuestion && fileInputs.length === 1;
    });
  }
}
