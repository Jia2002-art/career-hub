import type { DetectedField, UserProfile } from '../shared/types';
import { FieldType } from '../shared/types';
import { GENDER_OPTIONS, DEGREE_OPTIONS } from '../shared/constants';
import { getExtendedProfileFieldValue } from './profileFieldValue';
import { FieldMatcher } from '../utils/fieldMatcher';
import {
  bindCardRecordIndex,
  capturePopupAfterAction,
  openAndCapturePopup,
  pickFromPopup,
  readControlValue,
  scanFormCards,
  tryClickRightEdgeClearIcon,
  type FormCard,
  type FormFieldNode,
  type FormSectionKind,
} from './domFormEngine';

export type FillSection = 'all' | 'personal' | 'education' | 'experience' | 'projects' | 'awards';

const EDUCATION_FIELD_TYPES = new Set<FieldType>([
  FieldType.SCHOOL,
  FieldType.COLLEGE,
  FieldType.EDUCATION_TYPE,
  FieldType.MAJOR,
  FieldType.MAJOR_COURSES,
  FieldType.DEGREE,
  FieldType.GPA,
  FieldType.EDUCATION_START_DATE,
  FieldType.GRADUATION_DATE,
]);

const AWARD_FIELD_TYPES = new Set<FieldType>([
  FieldType.AWARD_NAME,
  FieldType.AWARD_ROLE,
  FieldType.AWARD_DATE,
  FieldType.AWARD_DESCRIPTION,
]);

const EXPERIENCE_FIELD_TYPES = new Set<FieldType>([
  FieldType.COMPANY,
  FieldType.POSITION,
  FieldType.START_DATE,
  FieldType.END_DATE,
  FieldType.DESCRIPTION,
]);

const PROJECT_FIELD_TYPES = new Set<FieldType>([
  FieldType.PROJECT_NAME,
  FieldType.PROJECT_ROLE,
  FieldType.PROJECT_START_DATE,
  FieldType.PROJECT_END_DATE,
  FieldType.PROJECT_DESCRIPTION,
]);

export class FormFiller {
  // 字节等网申页面常见模式：经历条目需要先点击“添加”才会出现空白行
  async prepareDynamicSections(profile: UserProfile, section: FillSection = 'all'): Promise<void> {
    if (section === 'all' || section === 'education') {
      await this.ensureEducationRows(profile.education.length);
    }
    if (section === 'all' || section === 'experience') {
      await this.ensureExperienceRows(profile.experience.length);
    }
  }

  async fillElementValues(
    values: Array<{
      element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
      value: string;
    }>,
    shouldContinue: () => boolean = () => true,
    canWrite: (element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement) => boolean = el => !el.value,
  ): Promise<number> {
    let filledCount = 0;

    for (const item of values) {
      if (!shouldContinue()) break;
      if (!item.value || !item.element.isConnected || item.element.disabled || !canWrite(item.element)) continue;
      try {
        await this.fillField(item.element, item.value);
        filledCount++;
      } catch {
        console.warn('候选值未能写入，请手动核对');
      }
    }

    return filledCount;
  }

  async fillFocusedControl(
    element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement,
    value: string
  ): Promise<boolean> {
    if (!element.isConnected || element.disabled) return false;

    await this.fillField(element, value);
    await this.wait(100);

    if (element.tagName === 'SELECT') {
      const select = element as HTMLSelectElement;
      const selectedText = select.options[select.selectedIndex]?.text || '';
      return select.value === value || selectedText === value;
    }

    if (element.getAttribute('role') === 'combobox' && element.closest('.ud__select')) {
      const container = element.closest<HTMLElement>(
        '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name]'
      );
      const selectedText = (
        container?.querySelector('.ud__select__selector__selectItem')?.textContent || ''
      ).trim();
      return selectedText === value || element.value === value;
    }

    return element.value === value;
  }

  // 整卡级填充：每张卡片整体绑定到唯一一条 UserProfile 记录，从结构上杜绝多段错位
  async fillCards(
    cards: FormCard[],
    profile: UserProfile,
    options?: { onlyEmpty?: boolean }
  ): Promise<{ filledCount: number; skippedCount: number }> {
    const onlyEmpty = Boolean(options?.onlyEmpty);
    const usedBySection: Record<FormSectionKind, Set<number>> = {
      personal: new Set(),
      education: new Set(),
      experience: new Set(),
      projects: new Set(),
      awards: new Set(),
      language: new Set(),
      other: new Set(),
    };
    let filledCount = 0;
    let skippedCount = 0;

    for (const card of cards) {
      const isRepeatable =
        card.section === 'education' ||
        card.section === 'experience' ||
        card.section === 'projects' ||
        card.section === 'awards';
      const recIdx = bindCardRecordIndex(card, profile, usedBySection[card.section]);
      if (isRepeatable && recIdx < 0) continue;
      const eduIdx = card.section === 'education' ? recIdx : 0;
      const expIdx = card.section === 'experience' ? recIdx : 0;
      const projIdx = card.section === 'projects' ? recIdx : 0;
      const awardIdx = card.section === 'awards' ? recIdx : 0;

      const customSec = (profile.customSections || []).find(
        s => s.title.trim() === card.sectionLabel.trim()
      );
      const customItem = customSec
        ? (
            (card.key
              ? customSec.items.find(it => it.title.trim() === card.key.trim())
              : undefined) ||
            customSec.items[card.index] ||
            customSec.items[0]
          )
        : undefined;

      // 同一张卡内若有成对的起止时间，先填结束时间再填开始时间，避免日期范围校验回滚
      const ordered = [...card.fields].sort((a, b) => {
        const pa = a.dateRole === 'end' ? 0 : a.dateRole === 'start' ? 1 : 2;
        const pb = b.dateRole === 'end' ? 0 : b.dateRole === 'start' ? 1 : 2;
        return pa - pb;
      });

      for (const field of ordered) {
        let value: string | null = null;
        // 精确父项补充字段优先覆盖同标签纯文本字段（例如 基本信息 › 年龄 = 24 优先于出生年月 2002-02）
        if (card.section === 'personal' && field.kind === 'text' && field.label && profile.personal.extraFields) {
          const normLbl = field.label.replace(/\s+/g, '').toLowerCase();
          const exactKey = Object.keys(profile.personal.extraFields).find(k => k.replace(/\s+/g, '').toLowerCase() === normLbl);
          if (exactKey && profile.personal.extraFields[exactKey]?.trim()) {
            value = profile.personal.extraFields[exactKey];
          }
        }
        if ((!value || !String(value).trim()) && field.confidence >= 0.5 && field.fieldType !== FieldType.UNKNOWN) {
          value = this.getValueForField(field.fieldType, profile, eduIdx, expIdx, awardIdx, projIdx);
        }
        // 若内置规则未命中（或所属大项/小项下有补充字段，如 基本信息 › 年龄），按父项 extraFields 精准回填
        if ((!value || !String(value).trim()) && field.label) {
          const normLbl = field.label.replace(/\s+/g, '').toLowerCase();
          const pickFromRecord = (rec?: Record<string, string>): string | null => {
            if (!rec) return null;
            const hitKey = Object.keys(rec).find(k => {
              const nk = k.replace(/\s+/g, '').toLowerCase();
              return nk === normLbl || (nk.length >= 2 && (nk.includes(normLbl) || normLbl.includes(nk)));
            });
            return hitKey ? rec[hitKey] : null;
          };
          if (card.section === 'personal') {
            value = pickFromRecord(profile.personal.extraFields);
          } else if (card.section === 'education') {
            value = pickFromRecord(profile.education[eduIdx]?.extraFields);
          } else if (card.section === 'experience') {
            value = pickFromRecord(profile.experience[expIdx]?.extraFields);
          } else if (card.section === 'projects') {
            value = pickFromRecord(profile.projects[projIdx]?.extraFields);
          } else if (card.section === 'awards') {
            value = pickFromRecord(profile.awards[awardIdx]?.extraFields);
          } else if (customItem) {
            value = pickFromRecord(customItem.fields);
          }
        }
        if (!value || !String(value).trim()) continue;

        const currentVal = readControlValue(field.element, field.kind, field.radioOptions);
        if (onlyEmpty && currentVal) {
          skippedCount += 1;
          continue;
        }

        try {
          const ok = await this.fillCardField(field, String(value).trim());
          if (ok) filledCount += 1;
        } catch (err) {
          console.error(`Failed to fill card field ${field.label} (${field.fieldType}):`, err);
        }
      }
    }

    // 若当前页存在常用证件/附件上传框（身份证正反面、证件照、成绩单、学籍验证报告），且本机已存文件，自动随表填入
    filledCount += await this.fillLocalAssetUploads(profile, onlyEmpty);

    this.dismissOpenPopups();
    console.log(`Card-based filling completed: filled=${filledCount}, skipped=${skippedCount}`);
    return { filledCount, skippedCount };
  }

  private async fillLocalAssetUploads(profile: UserProfile, onlyEmpty: boolean): Promise<number> {
    const assets = profile.localAssets;
    if (!assets || Object.keys(assets).length === 0) return 0;
    let uploaded = 0;
    const fileInputs = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    for (const inp of fileInputs) {
      if (onlyEmpty && inp.files && inp.files.length > 0) continue;
      const lbl = inp.id ? document.querySelector(`label[for="${CSS.escape(inp.id)}"]`) : null;
      const meta = `${inp.id} ${inp.name} ${inp.getAttribute('aria-label') || ''} ${lbl?.textContent || ''} ${inp.parentElement?.parentElement?.textContent || ''}`.toLowerCase();
      // 绝不误触主简历上传框（由单独的「上传简历」按钮控制）
      if (/resumekey|上传简历|简历附件|个人简历/.test(meta) && !/照片|证件照|身份证|成绩单|学籍/.test(meta)) {
        continue;
      }
      let slot = '';
      if (/(ocr.*front|id.*front|人像面|身份证正面)/i.test(meta) && !/(back|国徽面|反面|背面)/i.test(meta)) {
        slot = 'id_card_front';
      } else if (/(ocr.*back|id.*back|国徽面|身份证反面|身份证背面)/i.test(meta) && !/(front|人像面|正面)/i.test(meta)) {
        slot = 'id_card_back';
      } else if (/(portrait|avatar|photo|证件照|一寸照|个人照片|上传照片|免冠照|头像)/i.test(meta) && !/身份证/.test(meta)) {
        slot = 'photo';
      } else if (/(学籍|学信|在读证明|enrollment|verification)/i.test(meta)) {
        slot = 'enrollment_report';
      } else if (/(transcript|成绩单|学习成绩)/i.test(meta)) {
        slot = 'transcript';
      }
      const asset = slot ? assets[slot] : undefined;
      if (asset?.fileData) {
        try {
          await this.uploadResume(inp, asset.fileData, asset.fileName || `${slot}.jpg`);
          uploaded += 1;
        } catch { /* ignore */ }
      }
    }
    return uploaded;
  }

  private async fillCardField(field: FormFieldNode, value: string): Promise<boolean> {
    if (field.kind === 'radio' && field.radioOptions?.length) {
      const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase();
      const targetNorm = norm(value);
      const hit =
        field.radioOptions.find(opt => norm(opt.textContent || '') === targetNorm) ||
        field.radioOptions.find(opt => {
          const t = norm(opt.textContent || '');
          return Boolean(t && targetNorm && (t.includes(targetNorm) || targetNorm.includes(t)));
        });
      if (!hit) return false;
      hit.scrollIntoView({ block: 'center', inline: 'nearest' });
      await this.wait(60);
      const innerInput = hit.querySelector<HTMLInputElement>('input[type="radio"]');
      hit.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      hit.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
      hit.click();
      if (innerInput && !innerInput.checked) innerInput.click();
      await this.wait(80);
      return true;
    }

    if (field.kind === 'date') {
      if (field.readOnly || !(field.element instanceof HTMLInputElement)) {
        return await this.fillDatePickerField(field.element, value);
      }
      // 1) 若控件本身是带弹窗的日期选择器，先尝试弹窗点选
      const pickedViaPopup = await this.fillDatePickerField(field.element, value);
      if (pickedViaPopup) return true;

      // 2) 纯文本日期输入框（如飞书「获奖时间」仅接受 4 位年份、Moka 拆分年/月框）：按控件约束与回读校验自动降级格式
      const inputEl = field.element;
      const parsed = this.parseYearMonth(value);
      const candidates: string[] = [];
      const placeholder = inputEl.placeholder || '';
      if (field.datePart === 'year' && parsed) {
        candidates.push(String(parsed.year));
      } else if (field.datePart === 'month' && parsed) {
        candidates.push(String(parsed.month), String(parsed.month).padStart(2, '0'));
      } else {
        const prefersYearOnly =
          inputEl.maxLength === 4 ||
          (/(^|\D)(YYYY|年份|20\d{2})(\D|$)/i.test(placeholder) && !/MM|月/i.test(placeholder));
        if (prefersYearOnly && parsed) {
          candidates.push(String(parsed.year));
        }
        candidates.push(value);
        if (parsed) {
          const ym = `${parsed.year}-${String(parsed.month).padStart(2, '0')}`;
          const ymSlash = `${parsed.year}/${String(parsed.month).padStart(2, '0')}`;
          if (!candidates.includes(ym)) candidates.push(ym);
          if (!candidates.includes(ymSlash)) candidates.push(ymSlash);
          const yOnly = String(parsed.year);
          if (!candidates.includes(yOnly)) candidates.push(yOnly);
        }
      }

      for (const fmt of candidates) {
        inputEl.focus();
        this.fillInputField(inputEl, fmt);
        await this.wait(60);
        if ((inputEl.value || '').trim()) {
          inputEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
          await this.wait(50);
          this.dismissOpenPopups(inputEl);
          return true;
        }
      }
      this.dismissOpenPopups(inputEl);
      return false;
    }

    if (field.kind === 'combobox') {
      const trigger = field.element.closest<HTMLElement>(
        '.phoenix-select, .ud__select__selector, .ud__select, .atsx-select-selection, .atsx-select, ' +
        '.el-select, .ant-select-selector, .ant-select, .arco-select-view, .t-select, .n-base-selection, ' +
        '[class*="sd-Select-container" i], [class*="sd-Input-container" i], [class*="sd-Select" i], [class*="sd-Dropdown" i]'
      ) || field.element;

      let popup = await openAndCapturePopup(trigger);
      if (popup && await pickFromPopup(popup, value)) {
        this.dismissOpenPopups(field.element);
        return true;
      }

      // 可搜索下拉框（如飞书 学校/所在地、北森弹窗内搜索框 phoenix-input--hasPrefix、Moka sd-Select）：
      // 若已打开的弹窗内部自带搜索输入框，优先往弹窗内搜索框输入关键词！
      const popupSearchInput = popup?.isConnected
        ? popup.querySelector<HTMLInputElement>('input:not([type="hidden"]):not([readonly])')
        : null;
      const searchInput =
        popupSearchInput ||
        (field.element instanceof HTMLInputElement && !field.element.readOnly ? field.element : null) ||
        trigger.querySelector<HTMLInputElement>('input:not([type="hidden"]):not([readonly])');
      if (searchInput) {
        const isLocationField =
          field.fieldType === FieldType.CURRENT_ADDRESS || field.fieldType === FieldType.HOMETOWN;
        const keywords = [value];
        // 仅对省市组合（如「河南商丘」）追加末尾城市词；绝不把「苏州大学」截成「大学」
        if (isLocationField && value.length >= 4 && /[\u4e00-\u9fa5]{4,}/.test(value)) {
          keywords.push(value.slice(-2));
        }
        for (const kw of keywords) {
          const typedPopup = await capturePopupAfterAction(trigger, () => {
            searchInput.focus();
            // 绝不能对搜索框派发 blur，否则下拉会立刻关闭并取消搜索！
            this.fillInputField(searchInput, kw, true);
          }, 300);
          let activePopup = typedPopup || (popup && popup.isConnected ? popup : null);
          // 远程搜索（如学校库/城市库）可能需要 300~1000ms 返回候选项，最多轮询 5 次
          for (let attempt = 0; attempt < 5; attempt += 1) {
            if (!activePopup || !activePopup.isConnected) {
              const ariaHolder = trigger.matches('[aria-controls], [aria-owns]')
                ? trigger
                : trigger.querySelector<HTMLElement>('[aria-controls], [aria-owns]');
              const ctrlId = ariaHolder?.getAttribute('aria-controls') || ariaHolder?.getAttribute('aria-owns') || '';
              if (ctrlId) activePopup = document.getElementById(ctrlId);
            }
            if (!activePopup || !activePopup.isConnected) {
              // 兜底查找页面当前可见的下拉浮层（覆盖 AntD / 飞书 / 北森 / Moka Sugar Design / 通用 listbox）
              const visiblePopups = Array.from(
                document.querySelectorAll<HTMLElement>(
                  '.phoenix-select-dropdown, .phoenix-dropdown, .phoenix-menu, ' +
                  '.atsx-select-dropdown:not(.atsx-select-dropdown-hidden), ' +
                  '.ant-select-dropdown:not(.ant-select-dropdown-hidden), ' +
                  '.el-select-dropdown, .arco-select-popup, ' +
                  '[class*="sd-Dropdown" i], [class*="sd-Menu" i], [class*="sd-Popover" i], [class*="sd-List" i], ' +
                  '[role="listbox"], [role="tree"], [role="menu"]'
                )
              ).filter(el => {
                if (el === field.element || el.contains(field.element)) return false;
                const s = window.getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return (s.position === 'fixed' || s.position === 'absolute') && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0' && r.width >= 80 && r.height >= 28;
              });
              activePopup = visiblePopups.pop() || null;
            }
            if (activePopup && activePopup.isConnected) {
              popup = activePopup;
              if (await pickFromPopup(activePopup, kw) || (kw !== value && await pickFromPopup(activePopup, value))) {
                this.dismissOpenPopups(field.element);
                return true;
              }
            }
            await this.wait(200);
          }
        }
      }

      // 多级地区树 / 级联下拉框（如飞书「中国大陆 → 省 → 市」、北森/Moka「省份 → 城市 → 县区 + 确认」）
      if (popup && popup.isConnected && /[\u4e00-\u9fa5]{2,}/.test(value)) {
        const txt = popup.textContent || '';
        const isChinaRoot = /中国大陆|中国/.test(txt) && !/省份/.test(txt) && !txt.includes(value);
        const isProvinceCascader =
          (/省份/.test(txt) && /热门地区|城市/.test(txt)) ||
          (/(北京|上海|广东|江苏|浙江)/.test(txt) && /(河南|河北|山东|四川|湖北|安徽|福建)/.test(txt));
        if (isChinaRoot || isProvinceCascader) {
          if (isChinaRoot) {
            await (pickFromPopup(popup, '中国大陆') || pickFromPopup(popup, '中国'));
            await this.wait(260);
          }
          const cityToProv: Record<string, string> = {
            苏州: '江苏', 南京: '江苏', 无锡: '江苏', 常州: '江苏', 南通: '江苏', 徐州: '江苏', 扬州: '江苏',
            杭州: '浙江', 宁波: '浙江', 温州: '浙江', 嘉兴: '浙江', 绍兴: '浙江', 金华: '浙江',
            广州: '广东', 深圳: '广东', 东莞: '广东', 佛山: '广东', 珠海: '广东', 惠州: '广东', 中山: '广东',
            商丘: '河南', 郑州: '河南', 洛阳: '河南', 开封: '河南', 新乡: '河南', 南阳: '河南',
            武汉: '湖北', 成都: '四川', 西安: '陕西', 长沙: '湖南', 合肥: '安徽', 芜湖: '安徽',
            济南: '山东', 青岛: '山东', 烟台: '山东', 福州: '福建', 厦门: '福建', 泉州: '福建',
            沈阳: '辽宁', 大连: '辽宁', 哈尔滨: '黑龙江', 长春: '吉林', 昆明: '云南', 贵阳: '贵州',
            南宁: '广西', 海口: '海南', 石家庄: '河北', 太原: '山西', 南昌: '江西', 兰州: '甘肃',
            呼和浩特: '内蒙古', 银川: '宁夏', 西宁: '青海', 乌鲁木齐: '新疆', 拉萨: '西藏',
          };
          const cleanVal = value.replace(/[省市区县]$/, '');
          let parts: string[];
          if (value.length >= 4) {
            parts = [value.slice(0, 2), value.slice(2), value];
          } else if (cityToProv[cleanVal]) {
            parts = [cityToProv[cleanVal], cleanVal];
          } else {
            parts = [cleanVal];
          }
          let pickedAny = false;
          for (const part of parts) {
            if (await pickFromPopup(popup, part)) {
              pickedAny = true;
              await this.wait(260);
            }
          }
          if (pickedAny) {
            const clickConfirm = async (): Promise<boolean> => {
              const btn = Array.from(popup!.querySelectorAll<HTMLElement>('button, span, div')).find(
                el => el.children.length === 0 && /^(确认|确定)$/.test((el.textContent || '').trim())
              );
              if (!btn) return false;
              const target = btn.closest<HTMLElement>('button') || btn;
              if ((target as HTMLButtonElement).disabled) return false;
              target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
              target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
              target.click();
              await this.wait(200);
              return !popup!.isConnected || window.getComputedStyle(popup!).display === 'none';
            };
            const closed = await clickConfirm();
            // 若 Moka 三级省市区强制要求选到县区才启用「确认」，自动点选第一个区县再确认
            if (!closed && popup.isConnected && /县区/.test(popup.textContent || '')) {
              const firstDist = Array.from(popup.querySelectorAll<HTMLElement>('div, span, li')).find(el => {
                if (el.children.length > 0) return false;
                const t = (el.textContent || '').trim();
                return t.length >= 2 && t.length <= 12 && /(区|县|市|园区)$/.test(t) && !/^(县区|城市|省份|热门地区|北京市|上海市|深圳市|杭州市)$/.test(t);
              });
              if (firstDist) {
                firstDist.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
                firstDist.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
                firstDist.click();
                await this.wait(220);
                await clickConfirm();
              }
            }
            this.dismissOpenPopups(field.element);
            return true;
          }
        }
      }

      this.dismissOpenPopups(field.element);
      if (field.readOnly && field.element instanceof HTMLInputElement) {
        return await this.fillGenericDropdownField(field.element, value);
      }
      return false;
    }

    if (field.element instanceof HTMLInputElement && (
      field.fieldType === FieldType.SCHOOL ||
      field.fieldType === FieldType.MAJOR ||
      /has-suffix|hasSuffix/i.test(String(field.element.className || ''))
    )) {
      // 联想自动完成框（如 Moka 学校名称 / 专业名称）：输入时不立刻 blur，若弹出候选列表则自动点选具体条目才算完成
      const acPopup = await capturePopupAfterAction(field.element, () => {
        field.element.focus();
        this.fillInputField(field.element as HTMLInputElement, value, true);
      }, 380);
      if (acPopup && acPopup.isConnected) {
        await pickFromPopup(acPopup, value);
        this.dismissOpenPopups(field.element);
        return true;
      }
      field.element.dispatchEvent(new Event('blur', { bubbles: true, cancelable: true }));
      return true;
    }

    if (field.element instanceof HTMLInputElement || field.element instanceof HTMLTextAreaElement || field.element instanceof HTMLSelectElement) {
      await this.fillField(field.element, value);
      return true;
    }
    return false;
  }

  // 清空当前页面可见的表单控件（统一消费 domFormEngine + 悬停右侧清除图标 + 受控输入清空）
  async clearForm(): Promise<number> {
    let cleared = 0;
    const cards = scanFormCards();

    const attemptedBoxes = new Set<HTMLElement>();
    for (const card of cards) {
      for (const field of card.fields) {
        if (field.kind === 'radio') continue;
        if (field.element instanceof HTMLSelectElement) {
          if (field.element.selectedIndex > 0) {
            field.element.selectedIndex = 0;
            this.triggerEvents(field.element);
            cleared += 1;
          }
          continue;
        }
        if (field.readOnly || field.kind === 'combobox' || field.kind === 'date') {
          const box = field.element.closest<HTMLElement>(
            '.ud__select, .atsx-select, .ud__picker, .atsx-picker, .el-select, .ant-select, .el-date-editor, .ant-picker, ' +
            '[class*="sd-Select-container"], [class*="sd-Input-container"]'
          );
          if (box) attemptedBoxes.add(box);
          if (await tryClickRightEdgeClearIcon(field.element)) {
            cleared += 1;
            continue;
          }
        }
        if ((field.element instanceof HTMLInputElement || field.element instanceof HTMLTextAreaElement) && !field.element.readOnly) {
          if ((field.element.value || '').trim()) {
            field.element.focus();
            this.fillInputField(field.element, '');
            if (field.kind === 'date') {
              field.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', code: 'Backspace', bubbles: true }));
              field.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
            }
            cleared += 1;
          }
        }
      }
    }

    // 兜底：任何未在卡片扫描内但带清除图标的自定义下拉/日期控件
    const extraBoxes = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.ud__select, .atsx-select, .ud__picker, .atsx-picker, .el-select, .ant-select, .el-date-editor, .ant-picker, ' +
        '[class*="sd-Select-container"], [class*="sd-Input-container"]'
      )
    );
    for (const box of extraBoxes) {
      if (attemptedBoxes.has(box)) continue;
      if (await tryClickRightEdgeClearIcon(box)) cleared += 1;
    }

    // 清理已上传的简历/附件（重置原生 file input + 点击已上传文件条目的删除/移除图标）
    cleared += await this.clearUploadedAttachments();

    // 部分站点清空下拉/日期框后会异步弹出候选浮层，连收两次确保全部合上
    this.dismissOpenPopups();
    await this.wait(150);
    this.dismissOpenPopups();
    return cleared;
  }

  private async clearUploadedAttachments(): Promise<number> {
    let cleared = 0;

    // 1) 重置原生 <input type="file">
    const fileInputs = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="file"]'));
    for (const input of fileInputs) {
      if (input.files && input.files.length > 0) {
        try {
          input.value = '';
          this.triggerEvents(input);
          cleared += 1;
        } catch {
          // ignore
        }
      }
    }

    // 2) 点击已上传文件展示条（含 .pdf/.doc/.docx 或飞书 uploadFile 容器）上的删除/移除/× 图标
    const fileRows = Array.from(document.querySelectorAll<HTMLElement>('div, li')).filter(el => {
      const r = el.getBoundingClientRect();
      if (r.width < 60 || r.height === 0 || r.height > 120) return false;
      const cls = String(el.className || '');
      const txt = (el.textContent || '').replace(/\s+/g, ' ').trim();
      const isUploadCard = /uploadFile-loaded|upload-file|file-item|attachment-item/i.test(cls);
      const hasFileName = Boolean(txt && txt.length <= 160 && /\.(pdf|docx?)\b|上次上传/i.test(txt));
      if (!isUploadCard && !hasFileName) return false;
      return !Array.from(el.children).some(ch => {
        const cr = (ch as HTMLElement).getBoundingClientRect();
        return cr.height > 0 && /\.(pdf|docx?)\b|上次上传/i.test(ch.textContent || '') && Boolean(ch.querySelector('button, svg, [class*="delete" i], [class*="remove" i], [class*="close" i], [class*="clear" i]'));
      });
    });

    const clicked = new Set<Element>();
    for (const row of fileRows) {
      row.dispatchEvent(new PointerEvent('pointerover', { bubbles: true }));
      row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
      row.dispatchEvent(new MouseEvent('mouseenter', { bubbles: false }));
      await this.wait(40);

      const delBtn = row.querySelector<HTMLElement>(
        '[class*="delete" i], [class*="remove" i], [class*="trash" i], [class*="close" i], [class*="clear" i], ' +
        '[class*="icondelete" i], [class*="iconremove" i], [class*="iconclose" i], [class*="iconclear" i], ' +
        '[aria-label*="删除"], [aria-label*="移除"], [aria-label*="清除"], [title*="删除"], [title*="移除"]'
      ) || Array.from(row.querySelectorAll<HTMLElement>('button, a, span, i')).find(el => {
        const t = (el.textContent || '').trim();
        return /^(删除|移除|×|✕)$/.test(t);
      });

      if (delBtn && !clicked.has(delBtn)) {
        clicked.add(delBtn);
        delBtn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
        delBtn.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
        delBtn.click();
        cleared += 1;
        await this.wait(50);
      }
    }

    return cleared;
  }

  // 填充所有检测到的字段（onlyEmpty 模式下先按完整顺序计算多段下标，再跳过已填字段，避免后段错位）
  async fillForm(
    fields: DetectedField[],
    profile: UserProfile,
    options?: { onlyEmpty?: boolean; isFieldFilled?: (el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement) => boolean }
  ): Promise<{ filledCount: number; skippedCount: number }> {
    const onlyEmpty = Boolean(options?.onlyEmpty);
    const isFieldFilled = options?.isFieldFilled || ((el) => Boolean((el.value || '').trim()));
    console.log(`Filling ${fields.length} form fields (onlyEmpty=${onlyEmpty})`);

    const educationIndexes: Partial<Record<FieldType, number>> = {};
    const experienceIndexes: Partial<Record<FieldType, number>> = {};
    const projectIndexes: Partial<Record<FieldType, number>> = {};
    const awardRowIndexes = new Map<Element, number>();
    let fallbackAwardIndex = -1;
    let filledCount = 0;
    let skippedCount = 0;

    let handledRangeElements = new Set<Element>();
    if (!onlyEmpty) {
      handledRangeElements = await this.fillDateRangeFields(fields, profile);
    }
    const orderedFields = onlyEmpty
      ? fields
      : fields.filter(field => !handledRangeElements.has(field.element));
    const awardElements = orderedFields
      .filter(field => AWARD_FIELD_TYPES.has(field.fieldType as FieldType))
      .map(field => field.element);
    const awardRows = new Map(awardElements.map(element => [
      element,
      this.getAwardRowContainer(element, awardElements),
    ]));

    // 统计页面上已经填好的项目名，用于在补充空项时兜底挑选未填过的项目
    const usedProjectNames = new Set(
      orderedFields
        .filter(f => (f.fieldType as FieldType) === FieldType.PROJECT_NAME && isFieldFilled(f.element))
        .map(f => (f.element.value || '').trim().toLowerCase())
    );

    for (const field of orderedFields) {
      try {
        const fieldType = field.fieldType as FieldType;
        const educationIndex = this.getNextEducationIndex(fieldType, educationIndexes);
        const experienceIndex = this.getNextExperienceIndex(fieldType, experienceIndexes);
        const projectIndex = this.getNextProjectIndex(fieldType, projectIndexes);
        const awardRow = awardRows.get(field.element) || null;
        const awardIndex = AWARD_FIELD_TYPES.has(fieldType)
          ? this.getAwardIndex(awardRow, fieldType, awardRowIndexes, fallbackAwardIndex)
          : undefined;
        if (AWARD_FIELD_TYPES.has(fieldType) && !awardRow && fieldType === FieldType.AWARD_NAME) {
          fallbackAwardIndex += 1;
        }

        // 先推进所有多段索引，再判断是否已填跳过
        if (onlyEmpty && isFieldFilled(field.element)) {
          skippedCount += 1;
          continue;
        }

        let effectiveProjectIndex = projectIndex;
        if (
          onlyEmpty &&
          fieldType === FieldType.PROJECT_NAME &&
          typeof projectIndex === 'number' &&
          profile.projects.length > 0
        ) {
          const candidate = profile.projects[projectIndex];
          if (!candidate || usedProjectNames.has((candidate.name || '').trim().toLowerCase())) {
            const unusedIdx = profile.projects.findIndex(
              p => p.name && !usedProjectNames.has(p.name.trim().toLowerCase())
            );
            if (unusedIdx >= 0) effectiveProjectIndex = unusedIdx;
          }
        }

        const value = this.getValueForField(
          fieldType,
          profile,
          educationIndex,
          experienceIndex,
          awardIndex,
          effectiveProjectIndex
        );
        if (value !== null && value !== undefined && String(value).trim()) {
          await this.fillField(field.element, value);
          filledCount += 1;
          if (fieldType === FieldType.PROJECT_NAME) {
            usedProjectNames.add(String(value).trim().toLowerCase());
          }
        }
      } catch (error) {
        console.error(`Failed to fill field ${field.fieldType}:`, error);
      }
    }

    // 补充处理单选组（腾讯文档收集表 / 问卷星 / ElementUI / AntD 等的性别、最高学历等单选圆圈）
    const radioResult = await this.fillRadioGroups(profile, onlyEmpty);
    filledCount += radioResult.filledCount;
    skippedCount += radioResult.skippedCount;

    // 补充处理无 <input> 的自定义日期组件（如腾讯文档收集表的 .question[data-type="date"] .form-date-main）
    const customDateResult = await this.fillCustomDateWidgets(profile, onlyEmpty);
    filledCount += customDateResult.filledCount;
    skippedCount += customDateResult.skippedCount;

    this.dismissOpenPopups();
    console.log(`Form filling completed: filled=${filledCount}, skipped=${skippedCount}`);
    return { filledCount, skippedCount };
  }

  async fillRadioGroups(
    profile: UserProfile,
    onlyEmpty: boolean
  ): Promise<{ filledCount: number; skippedCount: number }> {
    let filledCount = 0;
    let skippedCount = 0;
    const processedContainers = new Set<HTMLElement>();

    const groupContainers = Array.from(
      document.querySelectorAll<HTMLElement>(
        '[role="radiogroup"], .form-choice-radio, .form-choice, .el-radio-group, .ant-radio-group, .arco-radio-group, ' +
        '[class*="radio-group"], [class*="radioGroup"], [class*="form-body-item"]'
      )
    );

    // 兼容原生 <input type="radio"> 但没有 radiogroup 包裹的情况
    const nativeRadios = Array.from(document.querySelectorAll<HTMLInputElement>('input[type="radio"]'));
    const byName = new Map<string, HTMLInputElement[]>();
    for (const r of nativeRadios) {
      const key = r.name || `anon-${r.parentElement?.className || ''}`;
      byName.set(key, [...(byName.get(key) || []), r]);
    }
    for (const radios of byName.values()) {
      if (radios.length < 2) continue;
      let parent: HTMLElement | null = radios[0].parentElement;
      for (let d = 0; parent && d < 5; d += 1) {
        if (radios.every(r => parent!.contains(r))) {
          groupContainers.push(parent);
          break;
        }
        parent = parent.parentElement;
      }
    }

    const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase();

    for (const container of groupContainers) {
      if (processedContainers.has(container)) continue;
      const rect = container.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;

      const options = Array.from(
        container.querySelectorAll<HTMLElement>(
          '[role="radio"], .form-choice-radio-option, .form-choice-option, .el-radio, .ant-radio-wrapper, .arco-radio, ' +
          '[class*="option-item"], [class*="choice-item"], [class*="radio-item"], label'
        )
      ).filter(el => {
        const r = el.getBoundingClientRect();
        const txt = (el.textContent || '').trim();
        return r.width > 0 && r.height > 0 && txt.length >= 1 && txt.length <= 24;
      });
      if (options.length < 2 || options.length > 12) continue;

      // 找题目标签（注意不要用宽泛的 [class*="question"] 误匹配到 .question-content）
      const questionBox =
        container.closest<HTMLElement>('.question-main-content, .question, [class*="form-item"], [class*="formItem"], section') ||
        container.parentElement;
      if (questionBox && processedContainers.has(questionBox)) continue;

      let questionLabel = '';
      if (questionBox) {
        const heading = questionBox.querySelector<HTMLElement>(
          '.question-title, [class*="title"], [class*="label"], legend, h1, h2, h3, h4, p'
        );
        if (heading && !options.some(opt => opt.contains(heading))) {
          questionLabel = (heading.textContent || '').trim();
        }
      }
      if (!questionLabel && questionBox?.previousElementSibling) {
        questionLabel = (questionBox.previousElementSibling.textContent || '').trim();
      }
      if (!questionLabel && container.previousElementSibling) {
        questionLabel = (container.previousElementSibling.textContent || '').trim();
      }
      questionLabel = questionLabel
        .replace(/^\s*[*＊]+\s*/, '')
        .replace(/^\s*\d{1,2}\s*[.、．]?\s+/, '')
        .replace(/\s*[:：]\s*$/, '')
        .replace(/\s+/g, ' ')
        .trim();
      if (!questionLabel) continue;

      const { fieldType, confidence } = FieldMatcher.matchFieldType('', '', '', questionLabel, 'radio', '');
      if (confidence < 0.5 || fieldType === FieldType.UNKNOWN) continue;

      processedContainers.add(container);
      if (questionBox) processedContainers.add(questionBox);

      const alreadyChecked = options.some(opt => {
        const input = opt.querySelector<HTMLInputElement>('input[type="radio"]');
        return Boolean(
          input?.checked ||
          opt.getAttribute('aria-checked') === 'true' ||
          /\b(is-checked|checked|selected|active)\b/i.test(String(opt.className || ''))
        );
      });
      if (onlyEmpty && alreadyChecked) {
        skippedCount += 1;
        continue;
      }

      const rawValue = this.getValueForField(fieldType, profile, 0, 0, 0, 0);
      if (!rawValue) continue;
      const targetNorm = norm(rawValue);

      const hit =
        options.find(opt => norm(opt.textContent || '') === targetNorm) ||
        options.find(opt => {
          const t = norm(opt.textContent || '');
          return Boolean(t && targetNorm && (t.includes(targetNorm) || targetNorm.includes(t)));
        });

      if (hit) {
        hit.scrollIntoView({ block: 'center', inline: 'nearest' });
        await this.wait(60);
        const innerInput = hit.querySelector<HTMLInputElement>('input[type="radio"]');
        hit.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
        hit.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
        hit.click();
        if (innerInput && !innerInput.checked) innerInput.click();
        filledCount += 1;
        await this.wait(80);
      }
    }

    return { filledCount, skippedCount };
  }

  async fillCustomDateWidgets(
    profile: UserProfile,
    onlyEmpty: boolean
  ): Promise<{ filledCount: number; skippedCount: number }> {
    let filledCount = 0;
    let skippedCount = 0;
    const dateQuestions = Array.from(
      document.querySelectorAll<HTMLElement>('.question[data-type="date"]')
    );
    for (const q of dateQuestions) {
      const trigger = q.querySelector<HTMLElement>('.form-date-main') || q.querySelector<HTMLElement>('.form-date');
      if (!trigger) continue;
      const r = trigger.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;

      const curText = (trigger.textContent || '').replace(/\s+/g, ' ').trim();
      const isFilled = Boolean(curText && !/^(年\/月(\/日)?|请选择|未填写|日期)$/i.test(curText));
      if (onlyEmpty && isFilled) {
        skippedCount += 1;
        continue;
      }

      const rawLabel = (q.querySelector('.question-title')?.textContent || '').trim();
      const label = rawLabel
        .replace(/^\s*[*＊]+\s*/, '')
        .replace(/^\s*\d{1,2}\s*[.、．]?\s+/, '')
        .replace(/\s*[:：]\s*$/, '')
        .trim();
      if (!label) continue;

      const { fieldType, confidence } = FieldMatcher.matchFieldType('', '', '', label, 'text', '');
      if (confidence < 0.5 || fieldType === FieldType.UNKNOWN) continue;

      const value = this.getValueForField(fieldType, profile, 0, 0, 0, 0);
      if (!value) continue;

      const ok = await this.fillDatePickerField(trigger, value);
      if (ok) filledCount += 1;
    }
    return { filledCount, skippedCount };
  }

  private async fillDateRangeFields(fields: DetectedField[], profile: UserProfile): Promise<Set<Element>> {
    const handled = new Set<Element>();
    const rangeFields = fields.filter(field => this.isDateRangeField(field.fieldType as FieldType));
    const groups = new Map<HTMLElement, DetectedField[]>();

    for (const field of rangeFields) {
      const container = field.element.closest<HTMLElement>(
        '[data-form-field-id="start_end_time"], [data-form-field-name="start_end_time"], [data-form-field-i18n-name="起止时间"]'
      );
      if (!container) continue;

      groups.set(container, [...(groups.get(container) || []), field]);
    }

    const sectionIndexes: Partial<Record<FillSection, number>> = {};
    const orderedGroups = Array.from(groups.entries()).sort(([a], [b]) => {
      const position = a.compareDocumentPosition(b);
      return position & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
    });

    for (const [container, groupFields] of orderedGroups) {
      const section = this.getSectionForElement(container);
      if (section !== 'education' && section !== 'experience') continue;

      const index = sectionIndexes[section] ?? 0;
      sectionIndexes[section] = index + 1;

      const source = section === 'education'
        ? profile.education[index]
        : profile.experience[index];
      if (!source) continue;

      const dates = this.getOrderedDateRange(source.startDate, source.endDate);
      const inputs = groupFields
        .map(field => field.element)
        .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);

      const startInput = inputs[0];
      const endInput = inputs[1];

      // 字节日期范围组件会校验“开始时间不能晚于结束时间”。
      // 先写右侧较晚时间，再写左侧较早时间，避免旧值触发校验回滚。
      if (endInput && dates.end) {
        await this.fillField(endInput, dates.end);
        handled.add(endInput);
      }
      if (startInput && dates.start) {
        await this.fillField(startInput, dates.start);
        handled.add(startInput);
      }
    }
    return handled;
  }

  private isDateRangeField(fieldType: FieldType): boolean {
    return [
      FieldType.EDUCATION_START_DATE,
      FieldType.GRADUATION_DATE,
      FieldType.START_DATE,
      FieldType.END_DATE,
    ].includes(fieldType);
  }

  private getSectionForElement(element: Element): FillSection | null {
    let current: Element | null = element;

    while (current && current !== document.body) {
      const text = (current.textContent || '').replace(/\s+/g, ' ');
      if (/教育经历|学历类型|学校名称|学院|导师/.test(text)) return 'education';
      if (/实习经历|没有实习经历|公司名称|职位名称/.test(text)) return 'experience';
      if (/项目经历|项目名称|项目角色/.test(text)) return 'projects';
      if (/基本信息|手机号码|个人证件/.test(text)) return 'personal';
      current = current.parentElement;
    }

    return null;
  }

  private async ensureEducationRows(targetCount: number): Promise<void> {
    if (targetCount <= 1) return;

    await this.ensureRows({
      moduleKeyword: '教育经历',
      rowFieldName: 'school',
      targetCount,
    });
  }

  private async ensureExperienceRows(targetCount: number): Promise<void> {
    if (targetCount === 0) return;

    const internshipModule = this.findModule('实习经历');
    const noExperienceCheckbox = internshipModule
      ?.querySelector<HTMLInputElement>('input[type="checkbox"]');
    const moduleText = (internshipModule?.textContent || '').replace(/\s+/g, ' ');

    if (noExperienceCheckbox?.checked || moduleText.includes('没有实习经历')) {
      noExperienceCheckbox?.click();
      await this.wait(500);
    }

    await this.ensureRows({
      moduleKeyword: '实习经历',
      rowFieldName: 'company',
      targetCount,
    });
  }

  private async ensureRows(options: {
    moduleKeyword: string;
    rowFieldName: string;
    targetCount: number;
  }): Promise<void> {
    for (let attempts = 0; attempts < options.targetCount + 3; attempts++) {
      const currentCount = this.countFieldsInModule(options.moduleKeyword, options.rowFieldName);
      if (currentCount >= options.targetCount) return;

      const addButton = this.findAddButton(options.moduleKeyword);
      if (!addButton) return;

      addButton.click();
      await this.wait(700);
    }
  }

  private findModule(keyword: string): HTMLElement | null {
    const modules = Array.from(
      document.querySelectorAll<HTMLElement>('[class*=applyFormModuleWrapper]')
    );

    return modules
      .filter(module => (module.textContent || '').includes(keyword))
      .sort((a, b) => b.querySelectorAll('input, textarea, select, button').length - a.querySelectorAll('input, textarea, select, button').length)[0] || null;
  }

  private countFieldsInModule(moduleKeyword: string, fieldName: string): number {
    const module = this.findModule(moduleKeyword);
    if (!module) return 0;

    return Array.from(module.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
      'input:not([type="hidden"]), textarea, select'
    )).filter(element => {
      const container = element.closest<HTMLElement>(
        '[data-form-field-id], [data-form-field-name], [data-form-field-i18n-name]'
      );
      return (
        element.getAttribute('data-form-field-name') === fieldName ||
        element.getAttribute('data-form-field-id') === fieldName ||
        container?.getAttribute('data-form-field-name') === fieldName ||
        container?.getAttribute('data-form-field-id') === fieldName
      );
    }).length;
  }

  private findAddButton(moduleKeyword: string): HTMLButtonElement | null {
    const module = this.findModule(moduleKeyword);
    if (!module) return null;

    return Array.from(module.querySelectorAll<HTMLButtonElement>('button'))
      .find(button => (button.textContent || '').trim() === '添加' && !button.disabled) || null;
  }

  private wait(ms: number): Promise<void> {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  private getNextEducationIndex(
    fieldType: FieldType,
    educationIndexes: Partial<Record<FieldType, number>>
  ): number | undefined {
    if (!EDUCATION_FIELD_TYPES.has(fieldType)) return undefined;

    const index = educationIndexes[fieldType] ?? 0;
    educationIndexes[fieldType] = index + 1;
    return index;
  }

  private getNextExperienceIndex(
    fieldType: FieldType,
    experienceIndexes: Partial<Record<FieldType, number>>
  ): number | undefined {
    if (!EXPERIENCE_FIELD_TYPES.has(fieldType)) return undefined;

    const index = experienceIndexes[fieldType] ?? 0;
    experienceIndexes[fieldType] = index + 1;
    return index;
  }

  private getNextProjectIndex(
    fieldType: FieldType,
    projectIndexes: Partial<Record<FieldType, number>>
  ): number | undefined {
    if (!PROJECT_FIELD_TYPES.has(fieldType)) return undefined;

    const index = projectIndexes[fieldType] ?? 0;
    projectIndexes[fieldType] = index + 1;
    return index;
  }

  private getAwardIndex(
    row: Element | null,
    fieldType: FieldType,
    rowIndexes: Map<Element, number>,
    fallbackIndex: number
  ): number {
    if (row) {
      const existing = rowIndexes.get(row);
      if (existing !== undefined) return existing;

      const index = rowIndexes.size;
      rowIndexes.set(row, index);
      return index;
    }

    return fieldType === FieldType.AWARD_NAME ? fallbackIndex + 1 : Math.max(fallbackIndex, 0);
  }

  private getAwardRowContainer(
    element: Element,
    awardElements: Element[]
  ): Element | null {
    const module = element.closest<HTMLElement>(
      '[data-form-module], [data-section], [data-module], [class*=applyFormModuleWrapper]'
    );
    if (!module || !this.isAwardModule(module)) return null;

    const markedRow = element.closest('[data-award-row], [data-repeat-item], [role="listitem"], fieldset');
    if (markedRow && module.contains(markedRow)) return markedRow;

    let current: Element | null = element.parentElement;
    while (current && current !== module) {
      const containedFields = awardElements.filter(candidate => current?.contains(candidate));
      if (containedFields.length >= 2) {
        const fieldBearingChildren = Array.from(current.children)
          .filter(child => containedFields.some(candidate => child.contains(candidate)));
        if (fieldBearingChildren.length >= 2
          && !fieldBearingChildren.every(child => this.isAwardFieldWrapper(child))) {
          return fieldBearingChildren.find(child => child.contains(element)) || null;
        }
        return current;
      }
      current = current.parentElement;
    }

    const moduleRows = Array.from(module.children)
      .filter(child => awardElements.some(candidate => child.contains(candidate)));
    return moduleRows.length >= 2
      ? moduleRows.find(child => child.contains(element)) || null
      : null;
  }

  private isAwardFieldWrapper(element: Element): boolean {
    const hasStableFieldAttribute = [
      'data-index',
      'data-form-field-id',
      'data-form-field-name',
      'data-form-field-i18n-name',
    ].some(attribute => element.hasAttribute(attribute));
    if (hasStableFieldAttribute) return true;

    const className = element.getAttribute('class') || '';
    const hasFieldContainerClass = /(?:^|\s)(?:form[-_]?group|form[-_]?item|field(?:-wrapper)?)(?:\s|$)/i
      .test(className);
    const hasDirectLabel = Boolean(element.querySelector(
      ':scope > label, :scope > [class*=label], :scope > [aria-label]'
    ));
    const controlCount = element.querySelectorAll(
      'input:not([type="hidden"]), textarea, select, [role="combobox"]'
    ).length;

    return controlCount === 1 && (hasFieldContainerClass || hasDirectLabel);
  }

  private isAwardModule(module: HTMLElement): boolean {
    const identifiers = [
      module.getAttribute('data-form-module'),
      module.getAttribute('data-section'),
      module.getAttribute('data-module'),
      module.getAttribute('aria-label'),
      module.querySelector('legend, [role="heading"], h1, h2, h3, h4, h5, h6')?.textContent,
    ].filter(Boolean).join(' ');

    return /奖项|荣誉|获奖|awards?|honou?rs?/i.test(identifiers);
  }

  resolveFieldValue(fieldType: FieldType, profile: UserProfile, awardIndex = 0): string | null {
    return this.getValueForField(fieldType, profile, 0, 0, awardIndex);
  }

  // 根据字段类型获取对应的值
  private getValueForField(
    fieldType: FieldType,
    profile: UserProfile,
    educationIndex = 0,
    experienceIndex = 0,
    awardIndex = 0,
    projectIndex = 0
  ): string | null {
    const education = profile.education[educationIndex];
    const experience = profile.experience[experienceIndex];
    const project = profile.projects[projectIndex];
    const award = profile.awards[awardIndex];
    const educationDates = this.getOrderedDateRange(education?.startDate, education?.endDate);
    const experienceDates = this.getOrderedDateRange(experience?.startDate, experience?.endDate);
    const projectDates = this.getOrderedDateRange(project?.startDate, project?.endDate);
    const extendedValue = getExtendedProfileFieldValue(fieldType, profile, educationIndex);
    if (extendedValue !== undefined) return extendedValue;

    switch (fieldType) {
      case FieldType.NAME:
        return profile.personal.name || null;

      case FieldType.GENDER:
        return this.normalizeGender(profile.personal.gender);

      case FieldType.BIRTH_DATE:
        return profile.personal.birthDate || null;

      case FieldType.PHONE:
        return profile.personal.phone || null;

      case FieldType.EMAIL:
        return profile.personal.email || null;

      case FieldType.WECHAT:
        return profile.personal.wechat || null;

      case FieldType.ID_CARD:
        return profile.personal.idCard || null;

      case FieldType.CURRENT_ADDRESS:
        return profile.personal.currentAddress || null;

      case FieldType.HOMETOWN:
        return profile.personal.hometown || null;

      case FieldType.SELF_EVALUATION:
        return profile.personal.selfEvaluation || null;

      case FieldType.SCHOOL:
        return education?.school || null;

      case FieldType.COLLEGE:
        return education?.college || this.inferCollege(education?.school, education?.major) || null;

      case FieldType.EDUCATION_TYPE:
        return education?.educationType || '统招全日制';

      case FieldType.MAJOR:
        return education?.major || null;

      case FieldType.DEGREE:
        return this.normalizeDegree(education?.degree);

      case FieldType.GPA:
        return education?.gpa || null;

      case FieldType.EDUCATION_START_DATE:
        return educationDates.start || null;

      case FieldType.GRADUATION_DATE:
        return educationDates.end || null;

      case FieldType.COMPANY:
        return experience?.company || null;

      case FieldType.POSITION:
        return experience?.position || null;

      case FieldType.START_DATE:
        return experienceDates.start || null;

      case FieldType.END_DATE:
        return experienceDates.end || null;

      case FieldType.DESCRIPTION:
        return experience?.description || null;

      case FieldType.PROJECT_NAME:
        return project?.name || null;

      case FieldType.PROJECT_ROLE:
        return project?.role || null;

      case FieldType.PROJECT_START_DATE:
        return projectDates.start || null;

      case FieldType.PROJECT_END_DATE:
        return projectDates.end || null;

      case FieldType.PROJECT_DESCRIPTION:
        return project?.description || null;

      case FieldType.AWARD_NAME:
        return award?.name || null;

      case FieldType.AWARD_ROLE:
        return award?.role || null;

      case FieldType.AWARD_DATE:
        return award?.date || null;

      case FieldType.AWARD_DESCRIPTION:
        return award?.description || null;

      case FieldType.SKILLS:
        return profile.skills.join(', ') || null;

      default:
        return null;
    }
  }

  private getOrderedDateRange(
    startDate?: string,
    endDate?: string
  ): { start: string; end: string } {
    if (!startDate || !endDate) {
      return { start: startDate || '', end: endDate || '' };
    }

    const startKey = this.toComparableDate(startDate);
    const endKey = this.toComparableDate(endDate);

    if (startKey && endKey && startKey > endKey) {
      return { start: endDate, end: startDate };
    }

    return { start: startDate, end: endDate };
  }

  private toComparableDate(value: string): string {
    const match = value.match(/(\d{4})\D{0,3}(\d{1,2})?/);
    if (!match) return '';

    const year = match[1];
    const month = (match[2] || '01').padStart(2, '0');
    return `${year}-${month}`;
  }

  private inferCollege(school?: string, major?: string): string {
    if (school === '北京大学' && major === '计算机科学与技术') {
      return '信息科学技术学院';
    }
    if (school === '浙江大学' && major === '软件工程') {
      return '软件学院';
    }
    if (school === '北京市第四中学') {
      return '理科实验班';
    }
    return '';
  }

  // 标准化性别值
  private normalizeGender(gender: string): string | null {
    if (!gender) return null;

    const genderLower = gender.toLowerCase();

    // 检查男性
    if (GENDER_OPTIONS.male.some((opt) => opt.toLowerCase() === genderLower)) {
      return '男';
    }

    // 检查女性
    if (GENDER_OPTIONS.female.some((opt) => opt.toLowerCase() === genderLower)) {
      return '女';
    }

    return gender;
  }

  // 标准化学历值
  private normalizeDegree(degree?: string): string | null {
    if (!degree) return null;

    const degreeLower = degree.toLowerCase();

    for (const values of Object.values(DEGREE_OPTIONS)) {
      if (values.some((v) => v.toLowerCase() === degreeLower)) {
        return values[0]; // 返回标准化的中文值
      }
    }

    return degree;
  }

  // 填充单个字段
  private async fillField(
    element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement,
    value: string
  ): Promise<void> {
    if (!element.isConnected || element.matches(':disabled')) throw new Error('控件已失效');
    if (element instanceof HTMLInputElement && ['date', 'month'].includes(element.type)) {
      const parts = value.trim().match(/^(\d{4})[-/.年](\d{1,2})(?:[-/.月](\d{1,2})日?|月)?$/);
      if (!parts || (element.type === 'date' && !parts[3])) throw new Error('日期精度不足');
      const probe = element.cloneNode() as HTMLInputElement;
      probe.value = [parts[1], parts[2].padStart(2, '0'),
        ...(element.type === 'date' ? [parts[3].padStart(2, '0')] : [])].join('-');
      if (!probe.value || !probe.validity.valid) throw new Error('日期无效');
      value = probe.value;
    }
    if (element.getAttribute('role') === 'combobox' && element.closest('.ud__select')) {
      const selected = await this.fillCustomSelectField(element as HTMLInputElement, value);
      if (selected) return;
    }

    // 北森 / AntD / ElementUI 等只读自定义日期选择器（仅对 readOnly 日期框走弹窗点选，可写日期框直接输入）
    if (
      element instanceof HTMLInputElement &&
      element.readOnly &&
      this.isDatePickerElement(element) &&
      (this.parseYearMonth(value) !== null || /^(至今|现在|present)$/i.test(value.trim()))
    ) {
      const picked = await this.fillDatePickerField(element, value);
      if (picked) return;
    }

    // 飞书 / ElementUI / AntD / Arco / TDesign / NaiveUI / 北森等自定义只读下拉框
    if (
      element instanceof HTMLInputElement &&
      element.readOnly &&
      (element.closest('.ud__select, .atsx-select, .el-select, .ant-select, .arco-select, .t-select, .n-select, [class*="select"]') ||
        /请选择|select/i.test(element.placeholder || ''))
    ) {
      const selected = await this.fillGenericDropdownField(element, value);
      if (selected) return;
    }

    if ('readOnly' in element && element.readOnly) throw new Error('只读控件需手动核对');
    // 根据元素类型进行不同的填充
    if (element.tagName === 'SELECT') {
      this.fillSelectField(element as HTMLSelectElement, value);
    } else {
      this.fillInputField(element as HTMLInputElement | HTMLTextAreaElement, value);
      // 联想/可搜索下拉框输入后会弹出候选列表：先尝试点选精确匹配项，再收起浮层
      if (
        element instanceof HTMLInputElement &&
        (element.getAttribute('role') === 'combobox' ||
          element.closest('.el-select, .ant-select, .arco-select, .t-select, .n-select, [class*="select"], [class*="autocomplete"], [class*="combobox"]'))
      ) {
        await this.wait(140);
        if (!this.tryCommitVisibleDropdownOption(value, element)) {
          this.dismissOpenPopups(element);
          throw new Error('请手动确认候选项');
        }
        this.dismissOpenPopups(element);
      }
    }

    // 等待一小段时间，确保事件处理完成
    await new Promise((resolve) => setTimeout(resolve, 50));
  }

  private tryCommitVisibleDropdownOption(value: string, element: HTMLInputElement): boolean {
    const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase();
    const targetNorm = norm(value);
    if (!targetNorm) return false;
    const candidates = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.el-select-dropdown__item, .ant-select-item-option, .arco-select-option, ' +
        '.t-select-option, .n-base-select-option, [role="option"], [class*="dropdown"] li, [class*="option"]'
      )
    ).filter(opt => {
      const s = window.getComputedStyle(opt);
      const r = opt.getBoundingClientRect();
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 20 && r.height > 12;
    });
    const exact = this.uniqueOption(element, candidates, targetNorm);
    if (exact) {
      exact.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      exact.click();
      return true;
    }
    return false;
  }

  private dismissOpenPopups(el?: HTMLElement): void {
    try {
      el?.blur();
      const active = document.activeElement as HTMLElement | null;
      if (active && active !== document.body && typeof active.blur === 'function') {
        active.blur();
      }
      const escInit = { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true, cancelable: true };
      el?.dispatchEvent(new KeyboardEvent('keydown', escInit));
      document.dispatchEvent(new KeyboardEvent('keydown', escInit));
      window.dispatchEvent(new KeyboardEvent('keydown', escInit));
      document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, view: window }));
      document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      document.body.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, cancelable: true, view: window }));
      document.body.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
      document.body.click();
    } catch {
      // ignore
    }
  }

  private isDatePickerElement(element: HTMLInputElement): boolean {
    if (element.type === 'date' || element.type === 'month') return false;
    if (element.closest('.el-date-editor, .ant-picker, .arco-picker, .t-date-picker, .n-date-picker, [class*="date"], [class*="picker"], [class*="calendar"]')) {
      return true;
    }
    return Boolean(element.readOnly && /请选择|日期|时间|年月|date/i.test(element.placeholder || ''));
  }

  private parseYearMonth(value: string): { year: number; month: number; day?: number; yearOnly?: boolean } | null {
    const trimmed = value.trim();
    const ym = trimmed.match(/^(\d{4})\D+(\d{1,2})(?:\D+(\d{1,2}))?/);
    if (ym) {
      const year = parseInt(ym[1], 10);
      const month = parseInt(ym[2], 10);
      const day = ym[3] ? parseInt(ym[3], 10) : undefined;
      if (year < 1990 || year > 2040 || month < 1 || month > 12) return null;
      return { year, month, day };
    }
    const yOnly = trimmed.match(/^(\d{4})$/);
    if (yOnly) {
      const year = parseInt(yOnly[1], 10);
      if (year < 1990 || year > 2040) return null;
      return { year, month: 1, yearOnly: true };
    }
    return null;
  }

  private async fillDatePickerField(element: HTMLElement, value: string): Promise<boolean> {
    const trimmed = value.trim();
    // 支持「至今」勾选框
    if (/^(至今|现在|present)$/i.test(trimmed)) {
      const row = element.closest<HTMLElement>('[class*="item"], [class*="field"], [class*="row"], div')?.parentElement;
      const checkboxLabel = row
        ? Array.from(row.querySelectorAll<HTMLElement>('label, span')).find(el => (el.textContent || '').trim() === '至今')
        : null;
      if (checkboxLabel) {
        checkboxLabel.click();
        await this.wait(120);
        return true;
      }
      return false;
    }

    const parsed = this.parseYearMonth(trimmed);
    if (!parsed) return false;
    const { year: targetYear, month: targetMonth, day: targetDay, yearOnly } = parsed;

    // 飞书 .atsx-date-picker-period-month-label 需要直接点击左半/右半自身；北森/Moka 日期控件外层是 .phoenix-select / sd-Select-container
    const trigger = element.matches('.atsx-date-picker-period-month-label')
      ? element
      : (element.closest<HTMLElement>(
          '.phoenix-date-picker, .phoenix-select, .el-date-editor, .ant-picker, .arco-picker, .t-date-picker, .n-date-picker, ' +
          '[class*="sd-Select-container"], [class*="sd-Input-container"], [class*="date-picker"], [class*="datePicker"], [class*="picker"]'
        ) || element);
    const diffPopup = await openAndCapturePopup(trigger);

    const findPopup = (): HTMLElement | null => {
      if (diffPopup && diffPopup.isConnected) {
        const s = window.getComputedStyle(diffPopup);
        const r = diffPopup.getBoundingClientRect();
        if (s.display !== 'none' && s.visibility !== 'hidden' && r.width >= 48 && r.height >= 36) {
          return diffPopup;
        }
      }
      const candidates = Array.from(
        document.querySelectorAll<HTMLElement>(
          '.phoenix-select-dropdown, .phoenix-popup, .phoenix-popover, ' +
          '.el-picker-panel, .ant-picker-dropdown, .arco-picker-dropdown, .t-date-picker__panel, .atsx-calendar, ' +
          '[class*="picker-panel"], [class*="pickerPanel"], [class*="date-picker-dropdown"], [class*="calendar"], [class*="Calendar"]'
        )
      ).filter(el => {
        if (el.contains(element)) return false;
        const s = window.getComputedStyle(el);
        const r = el.getBoundingClientRect();
        if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
        if (r.width < 120 || r.height < 120) return false;
        const txt = el.textContent || '';
        return /\b(19\d{2}|20\d{2})\b/.test(txt);
      });
      return candidates.pop() || null;
    };

    const popup = findPopup();
    if (!popup) return false;

    const clickCell = (panel: HTMLElement, predicate: (txt: string, el: HTMLElement) => boolean): boolean => {
      const all = Array.from(
        panel.querySelectorAll<HTMLElement>('a, button, span, li, td, div')
      ).filter(el => {
        if (el.children.length > 1) return false;
        const s = window.getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 12 && r.height > 12 && r.width < 360 && r.height < 64;
      });
      // 优先命中叶子节点（如 <td><a class="phoenix-calendar-month-panel-month">9月</a></td> 里的 <a>），
      // 事件从内层 <a> 冒泡到外层 <td>，两边绑定的 onClick 都能触发！
      const leaves = all.filter(el => el.children.length === 0);
      const containers = all.filter(el => el.children.length > 0);
      const ordered = [...leaves, ...containers];
      const hit = ordered.find(el => predicate((el.textContent || '').replace(/\s+/g, '').toLowerCase(), el));
      if (!hit) return false;
      const clickTarget = (hit.children.length === 1 && hit.firstElementChild instanceof HTMLElement)
        ? hit.firstElementChild
        : hit;
      clickTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      clickTarget.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      clickTarget.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
      clickTarget.click();
      return true;
    };

    const readDisplayedYear = (panel: HTMLElement): number | null => {
      const header = panel.querySelector<HTMLElement>('[class*="header"], [class*="Header"], thead') || panel;
      const m = (header.textContent || '').match(/\b(19\d{2}|20\d{2})\b/);
      return m ? parseInt(m[1], 10) : null;
    };

    const yearStr = String(targetYear);
    const yearLabels = new Set([yearStr, `${yearStr}年`]);
    const cnMonths = ['一月', '二月', '三月', '四月', '五月', '六月', '七月', '八月', '九月', '十月', '十一月', '十二月'];
    const enMonths = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
    const paddedMonth = String(targetMonth).padStart(2, '0');
    const explicitMonthLabels = new Set([
      `${targetMonth}月`,
      `${paddedMonth}月`,
      cnMonths[targetMonth - 1],
      enMonths[targetMonth - 1],
    ]);
    const bareMonthLabels = new Set([paddedMonth, String(targetMonth)]);

    // 0) 动态探测浮层选项格式：判断当前控件是「纯年份下拉」「纯月份下拉」还是「完整年月/日历面板」
    const leafTexts = Array.from(popup.querySelectorAll<HTMLElement>('li, a, button, span, div'))
      .filter(el => {
        if (el.children.length > 0) return false;
        const s = window.getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 10 && r.height > 10 && r.width < 360 && r.height < 64;
      })
      .map(el => (el.textContent || '').replace(/\s+/g, '').toLowerCase())
      .filter(Boolean);
    const yearOptCount = leafTexts.filter(t => /^(19\d{2}|20\d{2})年?$/.test(t)).length;
    const monthOptCount = leafTexts.filter(t => /^(0?[1-9]|1[0-2])月?$|^(一|二|三|四|五|六|七|八|九|十|十一|十二)月$/.test(t)).length;
    const popupHasDay28 = leafTexts.some(t => t === '28' || t === '28日');

    // 纯月份下拉框（例如 Moka 拆分出来的「月」下拉：选项只有 1..12 或 1月..12月）
    if (monthOptCount >= 6 && yearOptCount === 0 && !popupHasDay28) {
      const ok =
        clickCell(popup, (txt) => explicitMonthLabels.has(txt)) ||
        clickCell(popup, (txt) => bareMonthLabels.has(txt));
      await this.wait(120);
      this.dismissOpenPopups(element);
      return ok;
    }

    // 1) 分层/分栏选年：优先直接在当前浮层的年份列表/网格中点选目标年份（覆盖纯年份下拉、先选年再选月、左右双栏年|月）
    let pickedYearDirectly = clickCell(popup, (txt, el) =>
      yearLabels.has(txt) && !el.closest('[class*="header"], [class*="Header"]')
    );
    if (pickedYearDirectly) {
      await this.wait(180);
      // 若点击年份后浮层直接关闭，说明这就是一个纯年份下拉框，已完成！
      if (!findPopup()) {
        return true;
      }
    } else {
      // 2) 若面板头部自带上一年/下一年按钮（如北森 .phoenix-calendar-prev-year-btn / AntD super-prev / Moka icondoubleLeft），优先翻年保持在月份视图
      const initialYear = readDisplayedYear(popup);
      let adjustedByArrows = false;
      if (initialYear !== null && initialYear !== targetYear && Math.abs(targetYear - initialYear) <= 30) {
        for (let step = 0; step < 32; step += 1) {
          const curYear = readDisplayedYear(popup);
          if (curYear === null || curYear === targetYear) {
            adjustedByArrows = curYear === targetYear;
            break;
          }
          const goPrev = targetYear < curYear;
          const btn = popup.querySelector<HTMLElement>(
            goPrev
              ? '.phoenix-calendar-prev-year-btn, .el-icon-d-arrow-left, .ant-picker-header-super-prev-btn, [class*="icondoubleLeft" i], [class*="super-prev"], [class*="prev-year"], [class*="prevYear"], [aria-label*="前一年"], [aria-label*="上一年"], [title*="前一年"], [title*="上一年"]'
              : '.phoenix-calendar-next-year-btn, .el-icon-d-arrow-right, .ant-picker-header-super-next-btn, [class*="icondoubleRight" i], [class*="super-next"], [class*="next-year"], [class*="nextYear"], [aria-label*="后一年"], [aria-label*="下一年"], [title*="后一年"], [title*="下一年"]'
          );
          if (!btn) break;
          btn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
          btn.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
          btn.click();
          await this.wait(60);
        }
      }
      // 3) 若未通过箭头翻年到位，再尝试点击标题上的年份（如 2026年）切到年份网格选年
      if (!adjustedByArrows && readDisplayedYear(popup) !== targetYear) {
        const headerYear =
          popup.querySelector<HTMLElement>('[class*="year-select"], [class*="yearBtn"], [class*="header-year"]') ||
          Array.from(popup.querySelectorAll<HTMLElement>('button, a, span, div')).find(el => {
            if (el.children.length > 0) return false;
            const s = window.getComputedStyle(el);
            if (s.display === 'none' || s.visibility === 'hidden') return false;
            const txt = (el.textContent || '').replace(/\s+/g, '');
            return /^(19\d{2}|20\d{2})年?$/.test(txt);
          }) ||
          null;
        if (headerYear) {
          headerYear.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
          headerYear.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
          headerYear.click();
          await this.wait(180);
          const p2 = findPopup() || popup;
          pickedYearDirectly = clickCell(p2, (txt) => yearLabels.has(txt));
          if (pickedYearDirectly) await this.wait(180);
        }
      }
    }

    if (yearOnly && !findPopup()) {
      return true;
    }

    // 2) 点选目标月份（同时支持「9月 / 09月 / 九月 / Sep」以及双栏年月控件里的纯数字「09 / 9」）
    const monthPopup = findPopup() || popup;

    let clickedMonth = clickCell(monthPopup, (txt) => explicitMonthLabels.has(txt));
    // 用独立数字边界 (?<!\d)28(?!\d) 判断是否为日历面板，避免把年份列表里的「2028」误判成 28 号
    const hasDay28 = /(?<!\d)28(?!\d)/.test(monthPopup.textContent || '');
    if (!clickedMonth && !hasDay28) {
      clickedMonth = clickCell(monthPopup, (txt) => bareMonthLabels.has(txt));
    }
    if (!clickedMonth) {
      if (yearOnly && pickedYearDirectly) {
        this.dismissOpenPopups(element);
        return true;
      }
      this.dismissOpenPopups(element);
      return false;
    }
    await this.wait(150);

    // 3) 如果弹窗仍打开且变成选日期界面（含独立的 28 号），补点目标日期（默认 1 号）
    const stillOpen = findPopup();
    if (stillOpen && /(?<!\d)28(?!\d)/.test(stillOpen.textContent || '')) {
      const dayStr = String(targetDay || 1);
      clickCell(stillOpen, (txt, el) => txt === dayStr && !/prev|next|disabled|other/i.test(String(el.className || '')));
      await this.wait(120);
    }

    return true;
  }

  private uniqueOption(element: HTMLElement, options: HTMLElement[], target: string) {
    const owner = element.getAttribute('aria-controls') || element.getAttribute('aria-owns');
    const matches = options.filter(opt =>
      (!owner || document.getElementById(owner)?.contains(opt)) &&
      !opt.closest('[aria-disabled="true"], .is-disabled, .ant-select-item-option-disabled, [disabled]') &&
      (opt.textContent || '').replace(/\s+/g, '').toLowerCase() === target);
    return matches.length === 1 ? matches[0] : undefined;
  }

  private async fillGenericDropdownField(element: HTMLInputElement, value: string): Promise<boolean> {
    const trigger = element.closest<HTMLElement>(
      '.ud__select__selector, .ud__select, .atsx-select-selection, .atsx-select, ' +
      '.el-select, .ant-select-selector, .ant-select, .arco-select-view, .t-select, .n-base-selection'
    ) || element;

    trigger.scrollIntoView({ block: 'center', inline: 'nearest' });
    await this.wait(80);
    trigger.click();
    if (element !== trigger) element.click();
    await this.wait(280);

    const candidates = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.ud__select__list__item, .atsx-select-dropdown-menu-item, ' +
        '.el-select-dropdown__item, .ant-select-item-option, .arco-select-option, ' +
        '.t-select-option, .n-base-select-option, [role="option"], [class*="select-dropdown"] li, [class*="dropdown-menu-item"]'
      )
    ).filter(opt => {
      const style = window.getComputedStyle(opt);
      const rect = opt.getBoundingClientRect();
      return (
        style.display !== 'none' &&
        style.visibility !== 'hidden' &&
        rect.width > 0 &&
        rect.height > 0 &&
        !opt.classList.contains('is-disabled') &&
        opt.getAttribute('aria-disabled') !== 'true'
      );
    });

    const norm = (s: string) => s.replace(/\s+/g, '').toLowerCase();
    const targetNorm = norm(value);
    const target = this.uniqueOption(element, candidates, targetNorm);
    if (!target) {
      document.body.click();
      return false;
    }

    target.click();
    await this.wait(120);
    return true;
  }

  private async fillCustomSelectField(element: HTMLInputElement, value: string): Promise<boolean> {
    const selector = element.closest<HTMLElement>('.ud__select__selector');
    if (!selector) return false;

    selector.scrollIntoView({ block: 'center', inline: 'nearest' });
    await this.wait(100);
    selector.click();
    await this.wait(500);

    const dropdowns = Array.from(
      document.querySelectorAll<HTMLElement>('.ud__select__dropdown')
    );
    const dropdown = dropdowns
      .filter(candidate => {
        const style = window.getComputedStyle(candidate);
        return (
          !candidate.classList.contains('ud__select__dropdown-hidden') &&
          style.display !== 'none' &&
          style.visibility !== 'hidden'
        );
      })
      .pop();
    const options = Array.from(
      dropdown?.querySelectorAll<HTMLElement>('.ud__select__list__item') || []
    );
    const normalizedValue = value.trim().toLowerCase();
    const target = this.uniqueOption(element, options, normalizedValue.replace(/\s+/g, ''));
    if (!target) {
      document.body.click();
      return false;
    }

    target.dispatchEvent(new MouseEvent('mousedown', {
      bubbles: true,
      cancelable: true,
      view: window,
    }));
    target.dispatchEvent(new MouseEvent('mouseup', {
      bubbles: true,
      cancelable: true,
      view: window,
    }));
    target.click();

    const reactKey = Object.keys(target).find(
      key => key.startsWith('__reactEventHandlers$') || key.startsWith('__reactProps$')
    );
    const handlers = reactKey ? (target as any)[reactKey] : null;
    if (typeof handlers?.onClick === 'function') {
      handlers.onClick({
        target,
        currentTarget: target,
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

    await this.wait(150);
    return true;
  }

  // 填充下拉框
  private fillSelectField(element: HTMLSelectElement, value: string): void {
    const norm = (s: string) => s.normalize('NFKC').trim().toLowerCase();
    const tokens = element.multiple ? value.split(/[、,，;；]/) : [value];
    const options = Array.from(element.options).filter(o => o.value && !o.matches(':disabled'));
    const targets = tokens.map(token => {
      const key = norm(token);
      const hits = options.filter(o => key && (norm(o.value) === key || norm(o.text) === key));
      if (hits.length !== 1) throw new Error('选项缺失或存在歧义');
      return hits[0];
    });
    for (const option of Array.from(element.options)) option.selected = targets.includes(option);
    this.triggerEvents(element);
  }

  // 填充输入框（skipBlur=true 用于可搜索下拉框，避免 blur 立刻关掉候选浮层）
  private fillInputField(
    element: HTMLInputElement | HTMLTextAreaElement,
    value: string,
    skipBlur = false
  ): void {
    const oldValue = element.value;

    // 使用原生 setter 设置值（兼容 React）
    const nativeInputValueSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value'
    )?.set;

    const nativeTextAreaValueSetter = Object.getOwnPropertyDescriptor(
      window.HTMLTextAreaElement.prototype,
      'value'
    )?.set;

    if (element.tagName === 'INPUT' && nativeInputValueSetter) {
      nativeInputValueSetter.call(element, value);
    } else if (element.tagName === 'TEXTAREA' && nativeTextAreaValueSetter) {
      nativeTextAreaValueSetter.call(element, value);
    } else {
      element.value = value;
    }

    // React 受控输入会用 _valueTracker 判断值是否变化。
    // 先把 tracker 保持为旧值，再触发事件，React 才会接受新值。
    const trackedElement = element as HTMLInputElement & {
      _valueTracker?: { setValue: (value: string) => void };
      [key: string]: any;
    };
    trackedElement._valueTracker?.setValue(oldValue);

    // 触发所有相关事件
    this.triggerEvents(element, skipBlur);
  }

  // 触发表单事件（兼容 React/Vue/Angular）
  private triggerEvents(element: HTMLElement, skipBlur = false): void {
    const inputEvent = typeof InputEvent === 'function'
      ? new InputEvent('input', { bubbles: true, cancelable: true, inputType: 'insertText' })
      : new Event('input', { bubbles: true, cancelable: true });
    element.dispatchEvent(inputEvent);
    this.triggerReactChange(element, inputEvent);

    const events: Event[] = [
      new Event('change', { bubbles: true, cancelable: true }),
      new KeyboardEvent('keydown', { bubbles: true, cancelable: true }),
      new KeyboardEvent('keyup', { bubbles: true, cancelable: true }),
    ];
    if (!skipBlur) {
      events.splice(1, 0, new Event('blur', { bubbles: true, cancelable: true }));
    }

    events.forEach((event) => {
      element.dispatchEvent(event);
    });
  }

  private triggerReactChange(element: HTMLElement, nativeEvent: Event): void {
    const reactKey = Object.keys(element).find(
      key => key.startsWith('__reactEventHandlers$') || key.startsWith('__reactProps$')
    );
    const handlers = reactKey ? (element as any)[reactKey] : null;

    if (typeof handlers?.onChange !== 'function') return;

    handlers.onChange({
      target: element,
      currentTarget: element,
      type: 'change',
      nativeEvent,
      bubbles: true,
      cancelable: true,
      defaultPrevented: false,
      isDefaultPrevented: () => false,
      isPropagationStopped: () => false,
      persist: () => {},
    });
  }

  // 上传简历文件
  async uploadResume(
    fileInput: HTMLInputElement,
    fileData: string,
    fileName: string
  ): Promise<void> {
    try {
      // 将 base64 转换为 Blob
      const blob = this.base64ToBlob(fileData);

      // 创建 File 对象
      const file = new File([blob], fileName, { type: blob.type });

      // 创建 DataTransfer 对象
      const dataTransfer = new DataTransfer();
      dataTransfer.items.add(file);

      // 设置文件
      fileInput.files = dataTransfer.files;

      // 触发 change 事件
      this.triggerEvents(fileInput);

      console.log(`Resume uploaded: ${fileName}`);
    } catch (error) {
      console.error('Failed to upload resume:', error);
      throw error;
    }
  }

  // 将 base64 转换为 Blob
  private base64ToBlob(base64Data: string): Blob {
    // 提取 MIME 类型和数据
    const parts = base64Data.split(',');
    const mimeMatch = parts[0].match(/:(.*?);/);
    const mime = mimeMatch ? mimeMatch[1] : 'application/octet-stream';
    const base64String = parts[1] || parts[0];

    // 解码 base64
    const binaryString = atob(base64String);
    const bytes = new Uint8Array(binaryString.length);

    for (let i = 0; i < binaryString.length; i++) {
      bytes[i] = binaryString.charCodeAt(i);
    }

    return new Blob([bytes], { type: mime });
  }
}
