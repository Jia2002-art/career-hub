"""一键填表：个人投递资料 + 表单字段识别（纯逻辑，不依赖浏览器）。

设计参考常见校招网申自动填表工具：
- 字段识别综合 label / aria / placeholder / name / id / autocomplete 多个信号，
  用「别名精确匹配 > 标签包含 > 占位符 > 属性名」的优先级打分，并带负向词避免误填
  （如「紧急联系人电话」不会被当成手机号、「学校邮箱」归邮箱而不是学校）；
- 选项匹配支持别名组（本科/学士/大学本科、男/male、上海/上海市）；
- 浏览器侧的填表动作在 apply_browser.py 中完成，这里只负责「该填哪个字段、填什么值」，
  方便离线单测。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROFILE_PATH = ROOT / "data" / "autofill_profile.json"

# 前端表单与字段识别的唯一数据源（顺序即页面展示顺序）
PROFILE_FIELDS: list[dict[str, str]] = [
    {"key": "name", "label": "姓名", "placeholder": "如：张三", "group": "基本信息"},
    {"key": "gender", "label": "性别", "placeholder": "男 / 女", "group": "基本信息"},
    {"key": "phone", "label": "手机号", "placeholder": "11 位手机号", "group": "基本信息"},
    {"key": "email", "label": "邮箱", "placeholder": "name@example.com", "group": "基本信息"},
    {"key": "birthday", "label": "出生年月", "placeholder": "如：2003-05", "group": "基本信息"},
    {"key": "political_status", "label": "政治面貌", "placeholder": "如：共青团员 / 中共党员", "group": "基本信息"},
    {"key": "wechat", "label": "微信号", "placeholder": "微信号", "group": "基本信息"},
    {"key": "ethnicity", "label": "民族", "placeholder": "如：汉族", "group": "基本信息"},
    {"key": "hometown", "label": "籍贯", "placeholder": "如：河南郑州", "group": "基本信息"},
    {"key": "id_card", "label": "身份证号", "placeholder": "仅存本机，可留空", "group": "基本信息"},
    {"key": "school", "label": "学校", "placeholder": "如：苏州大学", "group": "教育背景"},
    {"key": "major", "label": "专业", "placeholder": "如：计算机科学与技术", "group": "教育背景"},
    {"key": "degree", "label": "学历", "placeholder": "本科 / 硕士 / 博士", "group": "教育背景"},
    {"key": "graduation_year", "label": "毕业时间", "placeholder": "如：2027-06", "group": "教育背景"},
    {"key": "target_city", "label": "意向城市", "placeholder": "如：上海 / 苏州 / 杭州", "group": "求职意向"},
    {"key": "current_city", "label": "现居城市", "placeholder": "如：苏州", "group": "求职意向"},
    {"key": "target_position", "label": "意向岗位", "placeholder": "留空则用职位表中的岗位名", "group": "求职意向"},
    {"key": "referral_code", "label": "内推码", "placeholder": "留空则用职位表中的内推码", "group": "求职意向"},
    {"key": "available_time", "label": "到岗时间", "placeholder": "如：2027-07 / 随时", "group": "求职意向"},
    {"key": "github", "label": "GitHub / 个人主页", "placeholder": "如：https://github.com/xxx", "group": "其他"},
    {"key": "self_evaluation", "label": "自我评价", "placeholder": "简短自我介绍（可留空）", "group": "其他"},
    {"key": "hobbies", "label": "兴趣爱好", "placeholder": "如：跑步、开源项目", "group": "其他"},
]

PROFILE_KEYS: tuple[str, ...] = tuple(f["key"] for f in PROFILE_FIELDS)

# 字段识别规则：(字段 key, 别名列表, 负向词列表)
# 别名里的英文只用于属性名（name/id）匹配；中文用于 label / placeholder / aria 匹配。
FIELD_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("name", (
        "姓名", "真实姓名", "中文姓名", "名字", "中文名",
        "fullname", "full_name", "realname", "real_name", "username", "user_name", "xingming",
    ), (
        "公司", "学校", "院校", "项目", "证书", "紧急", "联系人", "英文名", "导师", "推荐人",
        "内推人", "岗位", "职位", "专业", "曾用名", "用户名", "账号", "昵称", "文件", "附件",
        "获奖", "荣誉", "论文", "竞赛", "地址", "单位",
    )),
    ("gender", (
        "性别", "gender", "sex",
    ), ()),
    ("phone", (
        "手机号", "手机号码", "手机", "联系电话", "联系方式", "电话号码", "电话", "移动电话",
        "phone", "mobile", "cellphone", "telephone",
    ), (
        "紧急", "联系人", "家庭", "家长", "导师", "推荐人", "内推人", "固定电话", "座机", "区号", "验证码",
    )),
    ("email", (
        "电子邮箱", "邮箱", "邮件", "电子邮件", "email", "e-mail", "mail",
    ), (
        "紧急", "联系人", "导师", "推荐人", "内推人", "验证码",
    )),
    ("birthday", (
        "出生年月", "出生日期", "生日", "birthday", "birth_date", "date_of_birth",
    ), ()),
    ("political_status", (
        "政治面貌", "党派", "political_status", "political",
    ), ()),
    ("school", (
        "毕业院校", "就读院校", "学校名称", "学校", "院校", "school", "university", "college",
    ), (
        "邮箱", "公司", "高中", "初中", "小学", "所在地", "地址", "城市", "性质", "类型",
    )),
    ("major", (
        "所学专业", "专业名称", "专业", "major",
    ), (
        "技能", "课程", "排名", "绩点", "成绩", "证书", "特长", "类别", "类型", "人数",
    )),
    ("degree", (
        "最高学历", "学历", "学位", "degree", "education", "edu_level",
    ), (
        "毕业", "时间", "学校", "院校", "起止", "第一学历", "学历类型",
    )),
    ("graduation_year", (
        "毕业时间", "毕业年份", "毕业日期", "预计毕业时间", "预计毕业", "graduation",
        "graduation_date", "graduation_year", "grad_year",
    ), ()),
    ("current_city", (
        "现居城市", "现居住地", "现居地", "现居", "所在城市", "当前城市", "当前所在地",
        "目前所在地", "目前所在城市", "current_city", "current_location",
    ), ("意向", "期望", "目标", "工作地点")),
    ("target_city", (
        "意向工作城市", "期望工作城市", "意向工作地点", "期望工作地点", "意向城市", "期望城市",
        "意向地点", "期望地点", "工作地点", "期望地点", "意向地区", "期望地区",
        "target_city", "preferred_city", "work_city", "expected_city",
    ), ("现居", "当前", "目前", "出生", "籍贯", "户口", "学校", "公司", "面试", "考试")),
    ("target_position", (
        "意向岗位", "应聘岗位", "申请岗位", "目标岗位", "求职意向", "期望职位", "期望岗位",
        "应聘职位", "申请职位", "意向职位", "期望从事", "target_position", "desired_position",
        "position_applied", "job_intention", "apply_position",
    ), ("公司", "城市", "地点", "类别", "类型")),
    ("referral_code", (
        "内推码", "推荐码", "内推邀请码", "referral_code", "referral", "invite_code", "neitui",
    ), ()),
    ("available_time", (
        "到岗时间", "入职时间", "可到岗时间", "最快到岗", "可入职时间",
        "available_time", "available_date", "entry_time", "onboard_time",
    ), ()),
    ("github", (
        "个人主页", "个人网站", "博客", "作品集", "github", "portfolio", "website", "blog",
        "homepage", "personal_url",
    ), ("公司", "学校", "院校", "导师")),
)

# 选项别名组：值/选项文本只要命中同组任一项即可匹配
OPTION_GROUPS: tuple[tuple[str, ...], ...] = (
    ("男", "男性", "male", "m", "先生"),
    ("女", "女性", "female", "f", "女士"),
    ("本科", "学士", "大学本科", "本科生", "bachelor", "undergraduate"),
    ("硕士", "研究生", "硕士研究生", "master", "postgraduate"),
    ("博士", "博士研究生", "phd", "doctor", "doctorate"),
    ("中共党员", "党员", "中国共产党党员", "party member"),
    ("中共预备党员", "预备党员"),
    ("共青团员", "团员", "中国共产主义青年团团员"),
    ("群众", "普通群众"),
    ("全日制", "统招全日制", "全日制统招"),
    ("非全日制", "自考", "成人教育"),
)

_SKIP_LABEL_HINTS = ("验证码", "校验码", "搜索", "密码", "登录", "邀请码（选填）？")

_AUTOCOMPLETE_MAP = {
    "name": "name", "fullname": "name", "realname": "name",
    "email": "email",
    "tel": "phone", "tel-national": "phone", "mobile": "phone",
    "bday": "birthday", "bday-year": "birthday",
    "organization": "school",
}


def _s(value: Any) -> str:
    return str(value or "").strip()


def _norm(text: Any) -> str:
    """归一化标签文本：小写、去空白、去末尾冒号星号、全角括号转半角。"""
    s = _s(text).lower()
    s = s.replace("（", "(").replace("）", ")").replace("：", ":").replace("*", "")
    s = re.sub(r"\s+", "", s)
    return s.rstrip(":：?")


def _tokens(name: str) -> set[str]:
    """把 name/id 拆成词元：user_name / userName → {user, name}。"""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", _s(name))
    return {t for t in re.split(r"[^a-zA-Z0-9]+", s.lower()) if t}


def _attr_blob(name: str, el_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", f"{_s(name)} {_s(el_id)}".lower())


def _rule_score(rule_key: str, aliases: tuple[str, ...], negatives: tuple[str, ...],
                label: str, placeholder: str, aria: str, attr_blob: str, attr_tokens: set[str],
                autocomplete: str) -> int:
    primary = _norm(label) or _norm(aria)
    secondary = _norm(placeholder)
    for neg in negatives:
        n = _norm(neg)
        if n and (n in primary or n in secondary):
            return 0
    best = 0
    for alias in aliases:
        a = _norm(alias)
        if not a:
            continue
        is_ascii = a.isascii()
        if primary:
            if primary == a:
                best = max(best, 120)
            elif a in primary and len(a) >= 2:
                best = max(best, 70 + min(len(a), 12))
        if secondary and a in secondary and len(a) >= 2:
            best = max(best, 45 + min(len(a), 8))
        if is_ascii and len(a) >= 3:
            a_blob = re.sub(r"[^a-z0-9]+", "", a)
            if a_blob in attr_blob:
                best = max(best, 30 + min(len(a_blob), 10))
            if a in attr_tokens and len(a) >= 4:
                best = max(best, 35)
    if autocomplete:
        ac = _s(autocomplete).lower()
        mapped = _AUTOCOMPLETE_MAP.get(ac)
        if mapped == rule_key:
            best = max(best, 80)
        elif ac in ("tel", "email", "name") and rule_key == mapped:
            best = max(best, 80)
    return best


def guess_field(label: str = "", *, placeholder: str = "", aria: str = "", name: str = "",
                el_id: str = "", autocomplete: str = "", custom_keys: tuple[str, ...] = ()) -> str:
    """根据控件多路信号猜字段 key；无法识别返回空串。custom: 前缀表示自定义字段。"""
    label_text = _s(label)
    aria_text = _s(aria)
    placeholder_text = _s(placeholder)
    combined_primary = _norm(label_text) or _norm(aria_text) or _norm(placeholder_text)
    for hint in _SKIP_LABEL_HINTS:
        if hint in combined_primary:
            return ""

    # 用户自定义字段优先：标签精确相等 > 包含
    norm_label = _norm(label_text) or _norm(aria_text)
    best_custom, best_custom_score = "", 0
    for key in custom_keys:
        ck = _norm(key)
        if not ck:
            continue
        if norm_label and norm_label == ck:
            best_custom, best_custom_score = key, 150
            break
        if norm_label and (ck in norm_label or norm_label in ck) and min(len(ck), len(norm_label)) >= 2:
            if 90 > best_custom_score:
                best_custom, best_custom_score = key, 90

    attr_blob = _attr_blob(name, el_id)
    tokens = _tokens(name) | _tokens(el_id)
    best_key, best_score = "", 0
    for rule_key, aliases, negatives in FIELD_RULES:
        score = _rule_score(rule_key, aliases, negatives, label_text, placeholder_text,
                            aria_text, attr_blob, tokens, autocomplete)
        if score > best_score:
            best_key, best_score = rule_key, score

    if best_custom_score >= best_score and best_custom:
        return f"custom:{best_custom}"
    return best_key if best_score >= 30 else ""


def resolve_values(profile: dict[str, Any], job: dict[str, Any] | None = None) -> dict[str, str]:
    """把个人资料与职位信息合并成「字段 key → 待填值」，支持 {company}/{position} 占位符。"""
    job = job or {}
    ctx = {
        "company": _s(job.get("company")),
        "position": _s(job.get("position")),
        "city": _s(job.get("location")),
        "referral_code": _s(job.get("referral_code")),
        "source": _s(job.get("source_name")),
    }
    values: dict[str, str] = {}
    for key in PROFILE_KEYS:
        values[key] = _render(_s(profile.get(key)), ctx)
    edu_list = profile.get("education") or []
    if isinstance(edu_list, list) and edu_list and isinstance(edu_list[0], dict):
        first_edu = edu_list[0]
        if not values.get("school"):
            values["school"] = _s(first_edu.get("school"))
        if not values.get("major"):
            values["major"] = _s(first_edu.get("major"))
        if not values.get("degree"):
            values["degree"] = _s(first_edu.get("degree"))
        if not values.get("graduation_year"):
            values["graduation_year"] = _s(first_edu.get("endDate"))
    if not values.get("target_position"):
        values["target_position"] = ctx["position"]
    if not values.get("referral_code"):
        values["referral_code"] = ctx["referral_code"]
    if not values.get("target_city"):
        values["target_city"] = ctx["city"]
    for src in (profile.get("basic_extra_fields") or {}, profile.get("custom_fields") or {}):
        if isinstance(src, dict):
            for k, v in src.items():
                k = _s(k)
                if k:
                    values[f"custom:{k}"] = _render(_s(v), ctx)
    return values


def _render(value: str, ctx: dict[str, str]) -> str:
    if not value or "{" not in value:
        return value
    return re.sub(r"\{(\w+)\}", lambda m: ctx.get(m.group(1), ""), value)


def load_profile(path: Path = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    data: dict[str, Any] = {}
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = raw
    except (OSError, json.JSONDecodeError):
        data = {}
    return normalize_profile(data)


def save_profile(payload: dict[str, Any], path: Path = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    profile = normalize_profile(payload)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return profile


def _norm_extra_fields(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            ks, vs = _s(k)[:80], _s(v)[:500]
            if ks and vs:
                out[ks] = vs
    return out


def _norm_dict_list(raw: Any, fields: tuple[str, ...], prefix: str, max_items: int = 20) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw[:max_items]):
        if not isinstance(item, dict):
            continue
        row: dict[str, Any] = {f: _s(item.get(f))[:2000 if f == "description" else 200] for f in fields}
        extra = _norm_extra_fields(item.get("extraFields"))
        if not any(v for k, v in row.items() if k not in ("id", "educationType")) and not extra:
            continue
        if not row.get("id"):
            row["id"] = f"{prefix}-{i + 1}"
        if extra:
            row["extraFields"] = extra
        out.append(row)
    return out


def normalize_profile(data: dict[str, Any] | None) -> dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    out: dict[str, Any] = {
        key: _s(data.get(key))[:1000 if key == "self_evaluation" else 300]
        for key in PROFILE_KEYS
    }
    custom_raw = data.get("custom_fields")
    custom: dict[str, str] = {}
    if isinstance(custom_raw, dict):
        for k, v in custom_raw.items():
            k, v = _s(k)[:300], _s(v)[:500]
            if k and v:
                custom[k] = v
    out["custom_fields"] = custom
    out["resume_id"] = _s(data.get("resume_id"))
    out["education"] = _norm_dict_list(
        data.get("education"),
        ("id", "school", "college", "educationType", "major", "degree", "startDate", "endDate", "gpa", "ranking", "majorCourses"),
        "edu",
    )
    for edu in out["education"]:
        if not edu.get("educationType"):
            edu["educationType"] = "统招全日制"
    out["experience"] = _norm_dict_list(
        data.get("experience"),
        ("id", "company", "position", "startDate", "endDate", "description"),
        "exp",
    )
    out["projects"] = _norm_dict_list(
        data.get("projects"),
        ("id", "name", "role", "startDate", "endDate", "description"),
        "proj",
    )
    out["awards"] = _norm_dict_list(
        data.get("awards"),
        ("id", "name", "role", "date", "description"),
        "award",
    )
    out["certifications"] = _norm_dict_list(
        data.get("certifications"),
        ("id", "name", "issuer", "date", "credentialId"),
        "cert",
    )
    skills_raw = data.get("skills")
    skills: list[str] = []
    if isinstance(skills_raw, list):
        for s in skills_raw[:40]:
            t = _s(s)[:120]
            if t and t not in skills:
                skills.append(t)
    out["skills"] = skills

    # 动态大项（如「语言能力」「论文发表」「校园经历」等不存在于内置 Tab 的父级大项）
    builtin_sections = {"基本信息", "其它表单", "教育经历", "实习经历", "项目经历", "奖项 / 荣誉"}
    sec_raw = data.get("custom_sections")
    custom_sections: list[dict[str, Any]] = []
    if isinstance(sec_raw, list):
        for s_idx, sec in enumerate(sec_raw[:20]):
            if not isinstance(sec, dict):
                continue
            title = _s(sec.get("title"))[:60]
            if not title:
                continue
            items_out: list[dict[str, Any]] = []
            for i_idx, it in enumerate((sec.get("items") or [])[:20]):
                if not isinstance(it, dict):
                    continue
                it_title = _s(it.get("title"))[:120]
                fields_out: dict[str, str] = {}
                raw_fields = it.get("fields")
                if isinstance(raw_fields, dict):
                    for fk, fv in raw_fields.items():
                        fk_s, fv_s = _s(fk)[:80], _s(fv)[:500]
                        if fk_s and fv_s:
                            fields_out[fk_s] = fv_s
                if it_title or fields_out:
                    items_out.append({
                        "id": _s(it.get("id")) or f"item-{s_idx + 1}-{i_idx + 1}",
                        "title": it_title or f"第{i_idx + 1}项",
                        "fields": fields_out,
                    })
            custom_sections.append({
                "id": _s(sec.get("id")) or f"sec-{s_idx + 1}",
                "title": title,
                "items": items_out,
            })

    # 自动迁移历史保存在 custom_fields 中的字段到所属父项（不再保留游离的自定义字段页签）：
    # 1) 「新大项·小项·字段」→ custom_sections
    # 2) 「内置大项·小项·字段」→ 对应条目的 extraFields
    # 3) 其余扁平字段（如「年龄」）→ 基本信息 basic_extra_fields
    basic_extra = _norm_extra_fields(data.get("basic_extra_fields"))
    builtin_arr_map = {
        "教育经历": (out["education"], "school"),
        "实习经历": (out["experience"], "company"),
        "项目经历": (out["projects"], "name"),
        "奖项 / 荣誉": (out["awards"], "name"),
    }
    for ck, cv in list(custom.items()):
        parts = [p.strip() for p in ck.split("·")]
        if len(parts) == 3 and parts[0] and parts[2]:
            sec_title, grp_title, field_lbl = parts
            grp_clean = re.sub(r"#\d+$", "", grp_title).strip()
            if sec_title in builtin_arr_map:
                rows, key_f = builtin_arr_map[sec_title]
                hit_row = next((r for r in rows if _s(r.get(key_f)) == grp_clean), None) or (rows[0] if rows else None)
                if hit_row is not None:
                    hit_row.setdefault("extraFields", {}).setdefault(field_lbl, cv)
                else:
                    basic_extra.setdefault(field_lbl, cv)
            elif sec_title not in builtin_sections:
                target_sec = next((s for s in custom_sections if s["title"] == sec_title), None)
                if not target_sec and len(custom_sections) < 20:
                    target_sec = {"id": f"sec-{len(custom_sections) + 1}", "title": sec_title, "items": []}
                    custom_sections.append(target_sec)
                if target_sec is not None:
                    grp_name = grp_clean or "第1项"
                    target_item = next((it for it in target_sec["items"] if it["title"] == grp_name), None)
                    if not target_item and len(target_sec["items"]) < 20:
                        target_item = {
                            "id": f"item-{len(custom_sections)}-{len(target_sec['items']) + 1}",
                            "title": grp_name,
                            "fields": {},
                        }
                        target_sec["items"].append(target_item)
                    if target_item is not None:
                        target_item["fields"].setdefault(field_lbl, cv)
            else:
                basic_extra.setdefault(field_lbl, cv)
        else:
            basic_extra.setdefault(ck, cv)

    out["basic_extra_fields"] = basic_extra
    out["custom_fields"] = {}
    out["custom_sections"] = custom_sections
    return out


def profile_ready(profile: dict[str, Any]) -> bool:
    return bool(_s(profile.get("name")) or _s(profile.get("phone")) or _s(profile.get("email")))


# ---------- 选项匹配 ----------

def _option_aliases(value: str) -> list[str]:
    """返回与 value 同义组内的所有写法（含 value 自身）。"""
    v = _norm(value)
    out = [v] if v else []
    for group in OPTION_GROUPS:
        if any(_norm(g) == v or (_norm(g) and _norm(g) in v) for g in group):
            out.extend(_norm(g) for g in group)
    return list(dict.fromkeys(out))


def _clean_option(text: str) -> str:
    s = _norm(text)
    for prefix in ("请选择", "请输入", "选择"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    return s


def option_match_score(value: str, option_text: str, option_value: str = "") -> int:
    """给「资料值 vs 下拉选项」打分，0 表示不匹配。"""
    v_raw = _s(value)
    if not v_raw:
        return 0
    # 支持 "上海/杭州/苏州" 这类多选一写法
    parts = [p.strip() for p in re.split(r"[/、,，;；|]", v_raw) if p.strip()] or [v_raw]
    best = 0
    for part in parts:
        variants = _option_aliases(part)
        opt_texts = {_clean_option(option_text), _norm(option_value)}
        for opt in opt_texts:
            if not opt:
                continue
            for var in variants:
                if not var:
                    continue
                if opt == var:
                    best = max(best, 100)
                elif len(var) >= 2 and len(opt) >= 2 and (var in opt or opt in var):
                    best = max(best, 80)
        # 城市「上海」匹配「上海市」
        if best < 80:
            for var in variants:
                stripped = re.sub(r"(市|省|区|县)$", "", var)
                for opt in opt_texts:
                    if stripped and len(stripped) >= 2 and stripped == re.sub(r"(市|省|区|县)$", "", opt):
                        best = max(best, 85)
    return best


def choose_option(value: str, options: list[dict[str, str]]) -> tuple[int, dict[str, str]] | None:
    """从选项列表里选出最佳匹配，返回 (下标, 选项)；无匹配返回 None。"""
    best_idx, best_score = -1, 0
    for i, opt in enumerate(options):
        score = option_match_score(value, _s(opt.get("text")), _s(opt.get("value")))
        if score > best_score:
            best_idx, best_score = i, score
    if best_idx < 0:
        return None
    return best_idx, options[best_idx]
