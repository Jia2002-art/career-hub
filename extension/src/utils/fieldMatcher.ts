import { FIELD_PATTERNS } from '../shared/constants';
import { FieldType } from '../shared/types';

export class FieldMatcher {
  // 计算两个字符串的相似度 (Levenshtein距离)
  private static calculateSimilarity(str1: string, str2: string): number {
    const s1 = str1.toLowerCase();
    const s2 = str2.toLowerCase();

    const costs: number[] = [];
    for (let i = 0; i <= s1.length; i++) {
      let lastValue = i;
      for (let j = 0; j <= s2.length; j++) {
        if (i === 0) {
          costs[j] = j;
        } else if (j > 0) {
          let newValue = costs[j - 1];
          if (s1.charAt(i - 1) !== s2.charAt(j - 1)) {
            newValue = Math.min(Math.min(newValue, lastValue), costs[j]) + 1;
          }
          costs[j - 1] = lastValue;
          lastValue = newValue;
        }
      }
      if (i > 0) {
        costs[s2.length] = lastValue;
      }
    }

    const maxLength = Math.max(s1.length, s2.length);
    return maxLength === 0 ? 1 : 1 - costs[s2.length] / maxLength;
  }

  // 匹配字段类型
  static matchFieldType(
    name: string,
    id: string,
    placeholder: string,
    labelText: string,
    type: string,
    autocomplete: string
  ): { fieldType: FieldType; confidence: number } {
    const searchText = `${name} ${id} ${placeholder} ${labelText} ${autocomplete}`.toLowerCase();
    // 注意：Moka 等站点会在普通文本框上设置 autocomplete="new-password" 来禁用浏览器原生自动填充，
    // 因此密码拦截只看 name/id/placeholder/labelText（及 type="password"），绝不因 new-password 误杀正常字段！
    const nonAutoText = `${name} ${id} ${placeholder} ${labelText}`.toLowerCase();
    if (
      type === 'password' ||
      /验证码|紧急联系人|推荐人|密码|captcha|one-time-code|password/i.test(nonAutoText) ||
      /外语技能|语言技能/.test(labelText) ||
      (/^是否/.test(labelText.trim()) && !/是否全日制/.test(labelText.trim()))
    ) {
      return { fieldType: FieldType.UNKNOWN, confidence: 0 };
    }
    // 特殊类型直接匹配
    if (type === 'email') {
      return { fieldType: FieldType.EMAIL, confidence: 1.0 };
    }
    if (type === 'tel') {
      return { fieldType: FieldType.PHONE, confidence: 1.0 };
    }
    if (type === 'date' || /出生|年龄/.test(labelText)) {
      if (searchText.includes('birth') || /出生|年龄/.test(labelText)) {
        return { fieldType: FieldType.BIRTH_DATE, confidence: 0.9 };
      }
    }
    if (type === 'file') {
      return { fieldType: FieldType.RESUME_FILE, confidence: 0.8 };
    }

    // 字节等站点会使用 education_type 作为学历类型字段名。
    // 必须在通用的 education/school 模式前精确判断，避免被误识别成学校。
    if (/学历类型|学习形式|培养方式|是否全日制|education[_\s-]?type|study[_\s-]?type/.test(searchText)) {
      return { fieldType: FieldType.EDUCATION_TYPE, confidence: 1.0 };
    }

    const hasEducationContext = /教育|学校|院校|大学|学院|就读|入学|毕业|education|school|university|college|academic|enroll|enrol|admission/.test(searchText);
    const hasWorkContext = /工作|实习|公司|单位|入职|离职|岗位|职位|work|job|company|employer|intern|employment/.test(searchText);
    const isSchoolLike = /学校|院校|大学|毕业院校|拟毕业院校|就读院校|university|school|college|alma/.test(searchText);
    if (hasEducationContext && !hasWorkContext && !isSchoolLike) {
      if (/结束|毕业时间|毕业日期|毕业年月|预计毕业|拟毕业时间|to|end|finish|graduate|graduation/.test(searchText) && !/专业|学历|学位|证书|论文|去向/.test(searchText)) {
        return { fieldType: FieldType.GRADUATION_DATE, confidence: 0.95 };
      }
      if (/开始|起始|入学|就读开始|from|begin|enroll|enrol|admission|educationstart/.test(searchText)) {
        return { fieldType: FieldType.EDUCATION_START_DATE, confidence: 0.95 };
      }
    }

    if (hasWorkContext && !hasEducationContext) {
      if (/结束|离职|结束时间|to|end|finish/.test(searchText)) {
        return { fieldType: FieldType.END_DATE, confidence: 0.95 };
      }
      if (/开始|起始|入职|开始时间|from|begin|startdate/.test(searchText)) {
        return { fieldType: FieldType.START_DATE, confidence: 0.95 };
      }
    }

    const hasProjectContext = /项目|project/.test(searchText);
    if (hasProjectContext) {
      if (/名称|名字|项目名|name|title/.test(searchText) && !/公司|学校|学院|专业/.test(searchText)) {
        return { fieldType: FieldType.PROJECT_NAME, confidence: 0.98 };
      }
      if (/职务|角色|职位|担任|role|position/.test(searchText) || (type !== 'textarea' && /^职责(\s|$)/.test(labelText.trim()))) {
        return { fieldType: FieldType.PROJECT_ROLE, confidence: 0.96 };
      }
      if (/结束|终止|to|end|finish/.test(searchText)) {
        return { fieldType: FieldType.PROJECT_END_DATE, confidence: 0.96 };
      }
      if (/开始|起始|from|begin|start/.test(searchText)) {
        return { fieldType: FieldType.PROJECT_START_DATE, confidence: 0.96 };
      }
      if (/描述|详情|内容|职责|业绩|成果|description|detail/.test(searchText)) {
        return { fieldType: FieldType.PROJECT_DESCRIPTION, confidence: 0.96 };
      }
    }

    const hasAwardContext = /奖项|获奖|荣誉|award|honou?r/.test(searchText);
    if (hasAwardContext && !/学校|院校|专业|公司|项目/.test(labelText)) {
      if (/名称|名字|name|title/.test(searchText)) {
        return { fieldType: FieldType.AWARD_NAME, confidence: 0.98 };
      }
      if (/角色|担任|role/.test(searchText)) {
        return { fieldType: FieldType.AWARD_ROLE, confidence: 0.98 };
      }
      if (/时间|日期|date|time/.test(searchText)) {
        return { fieldType: FieldType.AWARD_DATE, confidence: 0.98 };
      }
      if (/描述|详情|description|detail/.test(searchText)) {
        return { fieldType: FieldType.AWARD_DESCRIPTION, confidence: 0.98 };
      }
    }

    // 遍历所有字段模式进行匹配
    const normalize = (s: string) => s.normalize('NFKC').toLowerCase()
      .replace(/^(请输入|请选择)/, '').replace(/[\s*:_-]/g, '');
    const scores = new Map<FieldType, number>();
    for (const [fieldType, patterns] of Object.entries(FIELD_PATTERNS)) {
      for (const pattern of patterns) {
        const alias = normalize(pattern);
        if (!alias) continue;
        [labelText, autocomplete, placeholder, name, id].forEach((signal, i) => {
          const key = normalize(signal);
          const score = key === alias ? [1, .98, .95, .93, .92][i]
            : alias.length >= 2 && key.includes(alias) ? .75
            : key.length >= 6 && key.length <= 64 && this.calculateSimilarity(key, alias) > .88 ? .65 : 0;
          const type = fieldType as FieldType;
          if (score > (scores.get(type) || 0)) scores.set(type, score);
        });
      }
    }
    const [first, second] = [...scores].sort((a, b) => b[1] - a[1]);
    const bestMatch = first && (!second || first[1] - second[1] > .04)
      ? { fieldType: first[0], confidence: first[1] }
      : { fieldType: FieldType.UNKNOWN, confidence: 0 };
    return bestMatch;
  }

  private static extractModuleContext(module: HTMLElement | null): string {
    if (!module) return '';

    const stableIdentifiers = [
      module.getAttribute('data-form-module'),
      module.getAttribute('data-section'),
      module.getAttribute('data-module'),
      module.getAttribute('aria-label'),
    ];
    const labelledBy = module.getAttribute('aria-labelledby');
    const labelledText = labelledBy
      ?.split(/\s+/)
      .map(id => module.ownerDocument?.getElementById(id)?.textContent || '')
      .join(' ');
    const headingText = module.querySelector(
      ':scope > legend, :scope > [role="heading"], :scope > h1, :scope > h2, ' +
      ':scope > h3, :scope > h4, :scope > h5, :scope > h6, ' +
      'legend, [role="heading"], h1, h2, h3, h4, h5, h6'
    )?.textContent;

    return [...stableIdentifiers, labelledText, headingText]
      .filter(Boolean)
      .join(' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  // 从元素中提取所有可能的标识符
  static extractIdentifiers(
    element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
  ): {
    name: string;
    id: string;
    placeholder: string;
    labelText: string;
    type: string;
    autocomplete: string;
  } {
    const fieldContainer = element.closest<HTMLElement>(
      '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name]'
    );
    const elementDataId = element.getAttribute('data-form-field-id') || '';
    const elementDataName = element.getAttribute('data-form-field-name') || '';
    const elementDataI18nName = element.getAttribute('data-form-field-i18n-name') || '';
    const containerDataId = fieldContainer?.getAttribute('data-form-field-id') || '';
    const containerDataName = fieldContainer?.getAttribute('data-form-field-name') || '';
    const containerDataI18nName = fieldContainer?.getAttribute('data-form-field-i18n-name') || '';

    const name = [
      element.getAttribute('name') || '',
      elementDataName,
      elementDataId,
      containerDataName,
      containerDataId,
    ].filter(Boolean).join(' ');
    const id = [
      element.id || '',
      elementDataId,
      containerDataId,
    ].filter(Boolean).join(' ');
    const placeholder = element.getAttribute('placeholder') || '';
    const type = element.getAttribute('type') || '';
    const autocomplete = element.getAttribute('autocomplete') || '';

    // 查找关联的 label
    let labelText = '';
    if (element.id) {
      const label = document.querySelector(`label[for="${CSS.escape(element.id)}"]`);
      if (label) {
        labelText = label.textContent || '';
      }
    }

    if (!labelText) {
      const root = element.getRootNode?.() as Document | ShadowRoot;
      labelText = (element.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id => id && root?.getElementById(id)?.textContent?.trim()).filter(Boolean).join(' ')
        || element.getAttribute('aria-label')?.trim() || '';
    }
    if (!labelText && fieldContainer) {
      const label = fieldContainer.querySelector(
        '.ud-formily-item-label label, .ud-formily-item-label, label'
      );
      if (label) {
        labelText = label.textContent || '';
      }
    }

    const currentVal = (element.value || '').trim();
    const elRect = element.getBoundingClientRect?.();
    const isInvalidLabel = (raw: string): boolean => {
      const s = raw.trim();
      if (!s || s.length > 36) return true;
      if (currentVal && s === currentVal) return true;
      if (/^\d{4}[-/.年]\d{1,2}([-/.月]\d{1,2}日?)?$/.test(s)) return true;
      if (/^\d+(\.\d+)?$/.test(s)) return true;
      if (/^[-\s~～—–/\\|·•:：*＊]+$/.test(s)) return true;
      if (/^(必填|选填|必填项未填写|此项为必填|不能为空|请填写|请输入|请选择|格式不正确|格式错误|删除|添加|中文|english|zh|en)$/i.test(s)) return true;
      return false;
    };

    // 通用表单项容器（ElementUI / AntD / Arco / TDesign / NaiveUI / 北森 / Moka / 腾讯文档收集表等）
    if (!labelText) {
      const genericItem = element.closest<HTMLElement>(
        '.el-form-item, .ant-form-item, .arco-form-item, .t-form__item, .n-form-item, ' +
        '.phoenix-form__item, .phoenix-form-item, .phoenix-field, ' +
        '.ivu-form-item, .form-item, [class*="form-item"], [class*="formItem"], ' +
        '[class*="field-item"], [class*="fieldItem"], .question-main-content, .question'
      );
      if (genericItem) {
        const labelEls = Array.from(genericItem.querySelectorAll<HTMLElement>(
          '.question-title, .el-form-item__label, .ant-form-item-label, .arco-form-item-label, ' +
          '.t-form__label, .n-form-item-label, label, [class*="label"]'
        ));
        for (const labelEl of labelEls) {
          if (labelEl.contains(element)) continue;
          const raw = (labelEl.textContent || '')
            .replace(/^\s*[*＊]+\s*/, '')
            .replace(/\s*[:：]\s*$/, '')
            .replace(/\s+/g, ' ')
            .trim();
          if (!isInvalidLabel(raw)) {
            labelText = raw;
            break;
          }
        }
      }
    }

    // 如果没有找到 label[for]，尝试找父级 label（排除像 Moka sd-Input-container 这样用 <label> 包裹输入值和下拉展示值的控件容器）
    if (!labelText) {
      const parentLabel = element.closest('label');
      const isWidgetWrapperLabel = Boolean(
        parentLabel && (
          /sd-input-container|sd-select-container|input-container|select-container/i.test(String(parentLabel.className || '')) ||
          parentLabel.querySelector('[class*="display-value"], [class*="selected-value"]')
        )
      );
      if (parentLabel && !isWidgetWrapperLabel) {
        const raw = (parentLabel.textContent || '').replace(/^\s*[*＊]+\s*/, '').replace(/\s+/g, ' ').trim();
        if (!isInvalidLabel(raw)) labelText = raw;
      }
    }
    const widgetRoot = element.closest<HTMLElement>(
      '.phoenix-select, .phoenix-input, .phoenix-date-picker, .phoenix-cascader, ' +
      '.ud__select, .atsx-select, .el-select, .ant-select, .arco-select, .t-select, .n-select, ' +
      '.el-date-editor, .ant-picker, .el-input, .ant-input-affix-wrapper, ' +
      '[class*="sd-Dropdown-container"], [class*="sd-Select-container"], [class*="sd-Input-container"], ' +
      '[class*="date-picker"], [class*="datePicker"], [class*="select-wrap"], [class*="input-wrap"]'
    );
    const controlRect = (widgetRoot || element).getBoundingClientRect?.() || elRect;
    // 真实字段标签必然在控件框的「左侧」或「正上方」，而不是重叠在输入框内部（如选中值/日期显示）
    const isOutsideControl = (node: HTMLElement): boolean => {
      if (!controlRect || controlRect.width === 0 || controlRect.height === 0) return true;
      const r = node.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return false;
      const isLeft = r.right <= controlRect.left + 20 && r.bottom > controlRect.top - 12 && r.top < controlRect.bottom + 12;
      const isAbove = r.bottom <= controlRect.top + 12 && r.left < controlRect.right + 40 && r.right > controlRect.left - 120;
      return isLeft || isAbove;
    };

    // 如果还是没有，先跳出输入框/下拉框/日期选择器内部包装，再向上最多 9 层查找位于控件左侧或上方的前驱兄弟节点
    if (!labelText) {
      let cur: HTMLElement | null = widgetRoot || element;
      for (let depth = 0; cur && depth < 9; depth += 1) {
        let sib = cur.previousElementSibling as HTMLElement | null;
        while (sib) {
          if (!sib.querySelector('input, textarea, select') && isOutsideControl(sib)) {
            const raw = (sib.textContent || '')
              .replace(/^\s*[*＊]+\s*/, '')
              .replace(/\s*[:：]\s*$/, '')
              .replace(/\s+/g, ' ')
              .trim();
            if (!isInvalidLabel(raw)) {
              labelText = raw;
              break;
            }
          }
          sib = sib.previousElementSibling as HTMLElement | null;
        }
        if (labelText) break;
        const parent: HTMLElement | null = cur.parentElement;
        if (!parent || parent === document.body) break;
        const inputsInParent = parent.querySelectorAll(
          'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]), textarea, select'
        ).length;
        const maxInputsAllowed = /^(年|月|年份|月份)$/i.test(placeholder.trim()) ? 4 : 2;
        if (inputsInParent > maxInputsAllowed) break;
        cur = parent;
      }
    }

    // 兜底：在仅包含当前单个输入控件的最小祖先里提取位于控件左侧或上方的短文本
    if (!labelText) {
      let cur: HTMLElement | null = element.parentElement;
      for (let depth = 0; cur && depth < 6 && cur !== document.body; depth += 1) {
        const inputsInCur = cur.querySelectorAll(
          'input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="checkbox"]):not([type="radio"]), textarea, select'
        ).length;
        if (inputsInCur > 1) break;
        const candidates = Array.from(cur.querySelectorAll<HTMLElement>('label, span, div, p, dt, th'));
        for (const node of candidates) {
          if (node.contains(element) || node.querySelector('input, textarea, select')) continue;
          if (!isOutsideControl(node)) continue;
          const raw = (node.textContent || '')
            .replace(/^\s*[*＊]+\s*/, '')
            .replace(/\s*[:：]\s*$/, '')
            .replace(/\s+/g, ' ')
            .trim();
          if (raw.length >= 2 && !isInvalidLabel(raw)) {
            labelText = raw;
            break;
          }
        }
        if (labelText) break;
        cur = cur.parentElement;
      }
    }

    if (!labelText) {
      labelText = [elementDataI18nName, containerDataI18nName].filter(Boolean).join(' ');
    }

    // 清理 label 里的必填星号、题号（如 *05 / 1. / 2、）与末尾冒号
    labelText = labelText
      .replace(/^\s*[*＊]+\s*/, '')
      .replace(/^\s*\d{1,2}\s*[.、．]?\s+/, '')
      .replace(/\s*[:：]\s*$/, '')
      .replace(/\s+/g, ' ')
      .trim();

    const moduleContainer = element.closest<HTMLElement>(
      '[data-form-module], [data-section], [data-module], [class*=applyFormModuleWrapper], ' +
      'section, fieldset, [class*="section"], [class*="module"], [class*="block"], [class*="card"]'
    );
    const moduleContext = this.extractModuleContext(moduleContainer);
    const contextText = `${moduleContext} ${labelText} ${name} ${id}`;

    if (/奖项|荣誉|获奖|award|honou?r/i.test(moduleContext)) {
      labelText = `${labelText} award-context 奖项`;
    }

    // 项目经历上下文消歧（职务 / 角色 / 开始时间 / 结束时间 / 描述）
    const pageHeadingForCtx = (element.ownerDocument?.querySelector('h1, h2, h3, [class*="title"]')?.textContent || '').trim();
    const combinedSectionCtx = moduleContext || pageHeadingForCtx;
    if (/项目经历|项目经验/.test(combinedSectionCtx) && !/教育经历|实习经历|工作经历/.test(moduleContext)) {
      if (/^(职务|角色|职责|职位|开始时间|起始时间|开始日期|结束时间|结束日期|描述|详细描述|详情|项目描述|项目名称)$/.test(labelText)) {
        labelText = `${labelText} project-context 项目`;
      }
    }

    // 单独的「开始时间 / 结束时间」结合所在模块（教育经历 vs 实习经历）消歧
    if (/^(开始时间|起始时间|开始日期|结束时间|结束日期)$/.test(labelText)) {
      const ctx = combinedSectionCtx;
      if (/教育经历|教育背景|学历信息/.test(ctx)) {
        labelText = labelText.includes('开始') || labelText.includes('起始')
          ? `${labelText} 入学时间 educationstart`
          : `${labelText} 毕业时间 graduation`;
      } else if (/实习经历|工作经历/.test(ctx)) {
        labelText = labelText.includes('开始') || labelText.includes('起始')
          ? `${labelText} 开始时间 startdate`
          : `${labelText} 结束时间 enddate`;
      }
    }

    if (fieldContainer && /起止时间|date range|start.*end|start_end/i.test(`${labelText} ${name} ${id}`)) {
      const fieldsInContainer = Array.from(
        fieldContainer.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
          'input:not([type="hidden"]), textarea, select'
        )
      );
      const fieldIndex = fieldsInContainer.indexOf(element);
      const isEducationRange = /教育经历|学历类型|学校名称|学院|导师/.test(contextText);
      const isWorkRange = /实习经历|工作经历|公司名称|职位名称|没有实习经历/.test(contextText);

      if (isEducationRange && fieldIndex === 0) {
        labelText = `${labelText} 入学时间 educationstart`;
      } else if (isEducationRange && fieldIndex === 1) {
        labelText = `${labelText} 毕业时间 graduation`;
      } else if (isWorkRange && fieldIndex === 0) {
        labelText = `${labelText} 开始时间 startdate`;
      } else if (isWorkRange && fieldIndex === 1) {
        labelText = `${labelText} 结束时间 enddate`;
      }
    }

    return { name, id, placeholder, labelText, type, autocomplete };
  }
}
