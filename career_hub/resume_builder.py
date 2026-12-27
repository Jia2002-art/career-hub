"""按风格生成简历：风格档案 + 结构化重排 + 规则改写（不调用大模型）。

底线与诊断规则一致：
- 只改结构、句式与措辞，不改事实：不新增数字、不升级职责、不编造经历；
- 每一处改写都记入 changes（规则编号 + 改前 + 改后 + 理由），可逐条对照原文；
- 缺失的量化指标 / 技术锚点不做占位杜撰，只进 pending，由本人补真实数据。

风格档案（style）全部由可解释规则组成：章节顺序、删减章节、句式模式、用词收紧、
术语统一、篇幅上限；范例引用来自素材库真实帖子，只做写法参考。
"""

from __future__ import annotations

import re
from typing import Any

from .classifier import JOB_TRACK_RULES, TECH_STACK_TERMS, _hit_terms
from .extractor import ACTION_WORDS, BULLET_PREFIX, METRIC_PATTERN
from .models import Snippet
from .store import Store

# ---------------------------------------------------------------- 规则目录

RULE_NOTES: dict[str, str] = {
    "S01": "章节顺序按风格重排",
    "S02": "删去与风格不符的章节",
    "S03": "去第一人称与口语连接词",
    "S04": "程度用词收紧（精通 → 熟悉）",
    "S05": "技术术语大小写统一",
    "S06": "去掉「负责 / 参与」等虚词开头",
    "S07": "结果前置（先给可验证结果，再讲方案）",
    "S08": "去掉动词后的「了」，句式更紧凑",
    "S09": "空白 / 标点 / 中英文间距整理",
}

# ---------------------------------------------------------------- 章节名归一

SECTION_ALIASES: dict[str, str] = {
    "基本信息": "基本信息", "个人信息": "基本信息", "联系方式": "基本信息", "个人资料": "基本信息",
    "教育经历": "教育经历", "教育背景": "教育经历", "教育": "教育经历",
    "专业技能": "专业技能", "技能清单": "专业技能", "技术栈": "专业技能", "技能": "专业技能",
    "专业技能与工具": "专业技能", "技术能力": "专业技能",
    "实习经历": "实习经历", "实习经验": "实习经历", "实习": "实习经历", "实习项目": "实习经历",
    "工作经历": "工作经历", "工作经验": "工作经历",
    "项目经历": "项目经历", "项目经验": "项目经历", "个人项目": "项目经历", "项目": "项目经历",
    "项目实践": "项目经历", "主要项目": "项目经历",
    "校园经历": "校园经历", "学生工作": "校园经历", "社团经历": "校园经历", "校园实践": "校园经历",
    "荣誉奖项": "荣誉奖项", "获奖情况": "荣誉奖项", "奖项": "荣誉奖项", "荣誉": "荣誉奖项",
    "证书": "证书", "资格证书": "证书",
    "自我评价": "自我评价", "个人总结": "自我评价", "个人评价": "自我评价", "自我总结": "自我评价",
    "兴趣爱好": "兴趣爱好", "兴趣特长": "兴趣爱好", "特长": "兴趣爱好",
    "其他": "其他",
}

EXPERIENCE_SECTIONS = {"实习经历", "项目经历", "工作经历"}

_ALIAS_ALT = "|".join(sorted((re.escape(k) for k in SECTION_ALIASES), key=len, reverse=True))
_HEAD_PURE = re.compile(
    r"^\s*(?:#{1,6}\s*)?[*\-—=【\[\s]*(" + _ALIAS_ALT + r")[*\-—=】\]\s：:]*$"
)
_HEAD_INLINE = re.compile(
    r"^\s*(?:#{1,6}\s*)?[*\-—=【\[\s]*(" + _ALIAS_ALT + r")[*\-—=】\]\s]*[：:]\s*(.+)$"
)

# 条目行：- / * / • / 1. / 1、 / （1） / ① 等（* 不吞掉 **加粗**）
_BULLET = re.compile(
    r"^(\s*)(?:[-–•·]|\*(?!\*)|(?:\(?\d{1,2}[.、)）])|[①②③④⑤⑥⑦⑧⑨])\s*"
)

# ---------------------------------------------------------------- 句子级改写

_COLLOQUIAL_LEAD = re.compile(
    r"(^|[，,；;。])\s*(?:然后|接着|就是|其实|反正|基本上|总之|另外还)\s*[，,]?\s*"
)
_FIRST_PERSON = re.compile(
    r"我(?:们)?(?=(?:主要)?(?:负责|参与|协助|设计|实现|开发|搭建|使用|通过|完成|做|在|将|把|独立))"
)
_WEAK_LEAD = re.compile(r"^(?:主要)?(?:负责|参与|协助|配合)(?:了|过|并)?\s*")
_LE_SUFFIX = re.compile(
    r"(" + "|".join(re.escape(w) for w in (
        "负责", "参与", "协助", "设计", "实现", "开发", "搭建", "重构", "优化", "引入",
        "接入", "解决", "部署", "主导", "完成", "编写", "改造", "落地", "维护", "构建",
    )) + r")了(?![，。；;])"
)
_CONCRETE_VERBS = tuple(
    w for w in list(ACTION_WORDS) + ["完成", "独立完成"] if w not in ("负责", "参与", "协助", "配合")
)
_BEFORE_AFTER = re.compile(r"(从\s*[\d,.]+|降至|降到|提升至|提升到|缩短|降低|提高到|→|->)")
# 结果前置只认「性能 / 效果类」指标，纯计数（如「4 个子工作流」）不算结果
_PERF_METRIC = re.compile(r"\d[\d,.]*\s*(?:%|％|倍|ms|QPS|TPS|并发|个百分点)", flags=re.IGNORECASE)
_CLAUSE_SPLIT = re.compile(r"[，,；;]")
_FULL_STOP = re.compile(r"。{2,}")
_COMMA_RUN = re.compile(r"[，,]{2,}")

_TECH_CANON: dict[str, str] = {
    t.lower(): t for t in TECH_STACK_TERMS
    if t.isascii() and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .+#/]*", t)
}
_TECH_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(k) for k in sorted(_TECH_CANON, key=len, reverse=True)) + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def _strip_colloquial(text: str) -> str:
    t = _COLLOQUIAL_LEAD.sub(lambda m: m.group(1), text)
    t = _FIRST_PERSON.sub("", t)
    return t.strip()


def _drop_le(text: str) -> str:
    return _LE_SUFFIX.sub(r"\1", text)


def _tidy_punctuation(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"\s*([，,；;：:。])\s*", r"\1", t)
    t = _COMMA_RUN.sub("，", t)
    t = _FULL_STOP.sub("。", t)
    t = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9])", r"\1 \2", t)
    t = re.sub(r"([A-Za-z0-9])([\u4e00-\u9fff])", r"\1 \2", t)
    return t.strip()


def _strip_weak_lead(text: str) -> str:
    m = _WEAK_LEAD.match(text)
    if not m:
        return text
    rest = text[m.end():]
    if rest.startswith(_CONCRETE_VERBS):
        return rest
    return text


def _normalize_tech(text: str) -> str:
    return _TECH_RE.sub(lambda m: _TECH_CANON[m.group(0).lower()], text)


def _impact_first(text: str) -> str:
    """把含「前后对比指标」的分句提前，其余分句保持原有先后。"""
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(text) if c.strip()]
    if len(clauses) < 2:
        return text
    idx = next((i for i, c in enumerate(clauses) if _PERF_METRIC.search(c) and _BEFORE_AFTER.search(c)), None)
    if idx is None:
        idx = next((i for i, c in enumerate(clauses) if _PERF_METRIC.search(c)), None)
    if not idx:
        return text
    lead = clauses[idx]
    rest = clauses[:idx] + clauses[idx + 1:]
    return f"{lead}；" + "，".join(rest)


# ---------------------------------------------------------------- 风格档案

STYLE_PROFILES: list[dict[str, Any]] = [
    {
        "id": "backend-impact",
        "name": "后端 / 系统岗 · 结果前置风",
        "tagline": "每条先给可验证结果，再讲技术方案与难点；适合后端、基础架构、中间件方向。",
        "suitable_for": ["后端开发", "服务端", "基础架构", "中间件"],
        "preferred_tracks": ["后端开发"],
        "writing_rules": [
            "条目结构：结果（前后对比 + 压测条件）→ 方案 → 难点",
            "去掉「负责 / 参与」等虚词开头，直接写动作与技术",
            "每条至少一个可复现指标（P95、QPS、耗时、错误率）",
            "「精通」收紧为「熟悉」，只留经得起追问的项",
            "术语大小写统一（Redis、MySQL、RocketMQ）",
        ],
        "section_order": ["基本信息", "教育经历", "专业技能", "实习经历", "项目经历",
                          "校园经历", "荣誉奖项", "证书", "其他"],
        "drop_sections": ["自我评价", "兴趣爱好"],
        "bullet_mode": "impact_first",
        "strip_leading": True,
        "downgrade_boast": True,
        "strip_colloquial": True,
        "normalize_tech": True,
        "max_bullet_chars": 110,
        "max_bullets_per_section": 4,
        "tech_focus": "中间件与机制（Redis + Lua、联合唯一索引、MQ 削峰）",
        "example_keywords": ["P95", "Redis", "MySQL", "QPS"],
    },
    {
        "id": "ai-app",
        "name": "AI 应用 / Agent 岗 · 项目优先风",
        "tagline": "项目经历排在实习之前，突出「架构 + 模型 + 评测效果」；适合 AI 应用开发、大模型应用方向。",
        "suitable_for": ["AI 应用开发", "Agent 开发", "大模型应用", "RAG"],
        "preferred_tracks": ["AI应用开发"],
        "writing_rules": [
            "项目经历前移到实习经历之前，先讲 AI 项目",
            "条目结构：效果（准确率 / 召回 / P95 延迟）→ 架构 → 关键取舍",
            "每条至少一个模型或框架锚点（Agent、RAG、LangGraph、评测集）",
            "写清评测口径与失败边界，不写「效果显著」这类空话",
            "「精通」收紧为「熟悉」",
        ],
        "section_order": ["基本信息", "教育经历", "专业技能", "项目经历", "实习经历",
                          "校园经历", "荣誉奖项", "证书", "其他"],
        "drop_sections": ["自我评价", "兴趣爱好"],
        "bullet_mode": "impact_first",
        "strip_leading": True,
        "downgrade_boast": True,
        "strip_colloquial": True,
        "normalize_tech": True,
        "max_bullet_chars": 120,
        "max_bullets_per_section": 4,
        "tech_focus": "模型链路与评测（Agent / RAG / LangGraph、评测集与指标口径）",
        "example_keywords": ["Agent", "RAG", "LLM", "LangGraph"],
    },
    {
        "id": "fresh-1page",
        "name": "校招一页 · 紧凑风",
        "tagline": "按一页纸压缩：每条 ≤ 80 字、每段 ≤ 3 条，删掉自我评价等非证据性章节。",
        "suitable_for": ["校招", "实习投递", "一页简历"],
        "preferred_tracks": [],
        "writing_rules": [
            "每条要点 ≤ 80 字，写不进去就拆成两条或删修饰语",
            "每段经历 ≤ 3 条，优先保留带指标与结果的条目",
            "删掉自我评价、兴趣爱好，把版面留给证据",
            "去掉「负责 / 参与」等虚词开头",
            "结果前置，先给数字再讲方案",
        ],
        "section_order": ["基本信息", "教育经历", "专业技能", "实习经历", "项目经历",
                          "荣誉奖项", "校园经历", "证书", "其他"],
        "drop_sections": ["自我评价", "兴趣爱好"],
        "bullet_mode": "impact_first",
        "strip_leading": True,
        "downgrade_boast": True,
        "strip_colloquial": True,
        "normalize_tech": True,
        "max_bullet_chars": 80,
        "max_bullets_per_section": 3,
        "tech_focus": "主栈 3–5 项（写得越少，越要经得起追问）",
        "example_keywords": ["P95", "Redis", "MySQL"],
    },
    {
        "id": "ats-plain",
        "name": "极简 ATS · 保真单栏风",
        "tagline": "不改句式、不改顺序，只做口语清理、用词收紧与术语统一；适合投递 ATS 筛选系统。",
        "suitable_for": ["ATS 投递", "国企 / 银行网申", "外企"],
        "preferred_tracks": [],
        "writing_rules": [
            "保持原有章节顺序与句式，不做大幅度重排",
            "只清理第一人称、口语连接词和重复标点",
            "「精通」收紧为「熟悉」",
            "技术术语大小写统一，便于关键词命中",
            "保留全部原始章节，不删除内容",
        ],
        "section_order": ["基本信息", "教育经历", "专业技能", "实习经历", "项目经历",
                          "工作经历", "校园经历", "荣誉奖项", "证书", "自我评价", "兴趣爱好", "其他"],
        "drop_sections": [],
        "keep_order": True,
        "bullet_mode": "keep",
        "strip_leading": False,
        "downgrade_boast": True,
        "strip_colloquial": True,
        "normalize_tech": True,
        "max_bullet_chars": 140,
        "max_bullets_per_section": 6,
        "tech_focus": "岗位 JD 中的原词（照 JD 用词写，不换同义词）",
        "example_keywords": ["Java", "Spring", "MySQL"],
    },
]


def _style_by_id(style_id: str) -> dict[str, Any]:
    for s in STYLE_PROFILES:
        if s["id"] == style_id:
            return s
    ids = ", ".join(s["id"] for s in STYLE_PROFILES)
    raise ValueError(f"未知风格：{style_id}（可选：{ids}）")


def _style_example(style: dict[str, Any], snippets: list[Snippet]) -> dict[str, Any] | None:
    if not snippets:
        return None
    kw = style.get("example_keywords", [])
    best: tuple[float, Snippet] | None = None
    for sn in snippets:
        score = len(sn.metrics) * 2 + (3 if sn.kind == "项目" else 0)
        score += sum(3 for k in kw if k in sn.text)
        if best is None or score > best[0]:
            best = (score, sn)
    if not best:
        return None
    sn = best[1]
    return {
        "title": sn.post_title, "text": sn.text, "metrics": sn.metrics,
        "tech_stack": sn.tech_stack, "source_url": sn.source_url,
    }


def _public_style(style: dict[str, Any], snippets: list[Snippet]) -> dict[str, Any]:
    return {
        "id": style["id"],
        "name": style["name"],
        "tagline": style["tagline"],
        "suitable_for": style["suitable_for"],
        "writing_rules": style["writing_rules"],
        "drop_sections": style["drop_sections"],
        "max_bullet_chars": style["max_bullet_chars"],
        "max_bullets_per_section": style["max_bullets_per_section"],
        "bullet_mode": style["bullet_mode"],
        "example": _style_example(style, snippets),
        # 仅用于展示/排障，不参与前端计算
        "header_prefix": "##",
    }


def list_styles(store: Store | None = None) -> dict[str, Any]:
    """风格档案列表（含素材库范例引用与规则目录），供 Web / MCP / CLI 共用。"""
    snippets = store.load_snippets() if store else []
    return {
        "styles": [_public_style(s, snippets) for s in STYLE_PROFILES],
        "rules": RULE_NOTES,
        "disclaimer": "风格引擎只重排结构与措辞，不新增数字、不改事实、不编造经历；"
                      "pending 中的缺口需本人补真实数据。",
    }


def _recommend_style(target_role: str) -> str:
    t = (target_role or "").strip()
    if not t:
        return ""
    hits = {track: len(_hit_terms(t, words)) for track, words in JOB_TRACK_RULES.items()}
    best = max(hits, key=lambda k: hits[k])
    if hits[best] <= 0:
        return ""
    for s in STYLE_PROFILES:
        if best in s["preferred_tracks"]:
            return s["id"]
    return ""


# ---------------------------------------------------------------- 结构化解析

def parse_sections(content: str) -> list[dict[str, Any]]:
    """把简历草稿切成章节：标题归一（别名 → 规范名）+ 合并同名章节，保持出现顺序。"""
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] = {"title": "基本信息", "raw_title": "", "lines": []}

    def push() -> None:
        if cur["lines"] or cur["raw_title"]:
            sections.append({"title": cur["title"], "raw_title": cur["raw_title"],
                             "lines": list(cur["lines"])})

    for raw in (content or "").replace("\r\n", "\n").splitlines():
        line = raw.rstrip()
        heading, inline = "", ""
        m_inline = _HEAD_INLINE.match(line)
        if m_inline and len(line) <= 60:
            heading, inline = SECTION_ALIASES[m_inline.group(1)], m_inline.group(2).strip()
        else:
            m_pure = _HEAD_PURE.match(line)
            if m_pure:
                heading = SECTION_ALIASES[m_pure.group(1)]
        if heading:
            push()
            cur = {"title": heading, "raw_title": line.strip(),
                   "lines": [inline] if inline else []}
            continue
        cur["lines"].append(line)
    push()

    merged: list[dict[str, Any]] = []
    index: dict[str, int] = {}
    for sec in sections:
        if sec["title"] in index:
            merged[index[sec["title"]]]["lines"].extend(sec["lines"])
        else:
            index[sec["title"]] = len(merged)
            merged.append(sec)
    return merged


# ---------------------------------------------------------------- 生成主体

def build_resume(content: str, style_id: str = "backend-impact", target_role: str = "",
                 store: Store | None = None, max_changes: int = 120) -> dict[str, Any]:
    """按风格档案重排/改写简历草稿，返回 markdown 与逐条变更、待补清单。"""
    style = _style_by_id(style_id)
    source = (content or "").replace("\r\n", "\n").strip()
    parsed = parse_sections(source)

    changes: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def add_change(rule: str, section: str, before: str, after: str, reason: str) -> None:
        if before == after or len(changes) >= max_changes:
            return
        changes.append({
            "rule": rule, "rule_name": RULE_NOTES[rule], "section": section,
            "before": before[:220], "after": after[:220], "reason": reason,
        })

    # S02 删除章节
    kept: list[dict[str, Any]] = []
    for sec in parsed:
        has_text = any(ln.strip() for ln in sec["lines"])
        if sec["title"] in style["drop_sections"] and has_text:
            preview = " / ".join(ln.strip() for ln in sec["lines"] if ln.strip())
            add_change("S02", sec["title"], preview[:200], "（已删除该章节）",
                       f"「{style['name']}」不保留该章节，把篇幅留给可验证的证据")
        else:
            kept.append(sec)

    # S01 章节重排（稳定排序，未列入顺序表的章节排到最后）
    order = style["section_order"]

    def rank(sec: dict[str, Any]) -> int:
        return order.index(sec["title"]) if sec["title"] in order else len(order)

    original_titles = [s["title"] for s in kept]
    ordered = kept if style.get("keep_order") else sorted(kept, key=rank)
    new_titles = [s["title"] for s in ordered]
    if new_titles != original_titles:
        add_change("S01", "-", " > ".join(original_titles), " > ".join(new_titles),
                   "按风格约定的章节顺序重排，让 HR 在固定位置找到关键信息")

    blocks: list[str] = []
    total_bullets = 0
    rewritten_bullets = 0
    out_sections: list[dict[str, Any]] = []

    for sec in ordered:
        title = sec["title"]
        out_lines: list[str] = []
        bullet_count = 0
        for raw in sec["lines"]:
            if not raw.strip():
                continue
            m = _BULLET.match(raw)
            is_bullet = bool(m)
            text = raw[m.end():].strip() if is_bullet else raw.strip()
            if not text:
                continue
            before_text = text
            t = text

            if style["strip_colloquial"]:
                nt = _strip_colloquial(t)
                if nt != t:
                    add_change("S03", title, t, nt, "去掉第一人称与口语连接词，改成书面表达")
                    t = nt
                nt = _drop_le(t)
                if nt != t:
                    add_change("S08", title, t, nt, "去掉动词后的「了」，句式更紧凑")
                    t = nt
            if is_bullet and style["strip_leading"]:
                nt = _strip_weak_lead(t)
                if nt != t:
                    add_change("S06", title, t, nt, "去掉「负责 / 参与」等虚词开头，直接写动作与技术贡献")
                    t = nt
            if style["downgrade_boast"]:
                nt = t.replace("精通", "熟悉")
                if nt != t:
                    add_change("S04", title, t, nt, "「精通」收紧为「熟悉」，只保留经得起追问的项")
                    t = nt
            if style["normalize_tech"]:
                nt = _normalize_tech(t)
                if nt != t:
                    add_change("S05", title, t, nt, "技术术语大小写与写法统一，便于 ATS 与关键词检索命中")
                    t = nt
            if is_bullet and style["bullet_mode"] == "impact_first":
                nt = _impact_first(t)
                if nt != t:
                    add_change("S07", title, t, nt, "把可验证结果前置，先给结论再讲方案")
                    t = nt
            nt = _tidy_punctuation(t)
            if nt != t:
                add_change("S09", title, t, nt, "压缩多余空白与重复标点，统一中英文间距")
                t = nt

            if is_bullet:
                bullet_count += 1
                if t != before_text:
                    rewritten_bullets += 1

            # 待补清单：只提示，不代填（不编造数字）
            if is_bullet and title in EXPERIENCE_SECTIONS:
                if not METRIC_PATTERN.search(t):
                    pending.append({
                        "section": title, "kind": "metric", "text": t[:160],
                        "reason": f"缺可复现指标；按「{style['name']}」补：基线 → 结果 + 测试条件",
                    })
                elif not _hit_terms(t, TECH_STACK_TERMS):
                    pending.append({
                        "section": title, "kind": "tech", "text": t[:160],
                        "reason": f"缺技术锚点；该风格偏好：{style['tech_focus']}",
                    })
                if len(t) > style["max_bullet_chars"]:
                    pending.append({
                        "section": title, "kind": "too_long", "text": t[:80] + ("…" if len(t) > 80 else ""),
                        "reason": f"本条 {len(t)} 字，超出该风格建议的 ≤{style['max_bullet_chars']} 字，"
                                  "建议拆成两条或删修饰语",
                    })

            out_lines.append(f"- {t}" if is_bullet else t)

        if bullet_count > style["max_bullets_per_section"]:
            pending.append({
                "section": title, "kind": "density", "text": f"{bullet_count} 条要点",
                "reason": f"该风格建议「{title}」≤{style['max_bullets_per_section']} 条，"
                          "优先保留带指标与结果的条目",
            })

        if out_lines:
            blocks.append(f"## {title}\n" + "\n".join(out_lines))
            out_sections.append({"title": title, "bullets": bullet_count, "lines": len(out_lines)})

    markdown = "\n\n".join(blocks)
    total_bullets = sum(s["bullets"] for s in out_sections)
    snippets = store.load_snippets() if store else []

    return {
        "style": _public_style(style, snippets),
        "target_role": target_role,
        "recommended_style": _recommend_style(target_role),
        "markdown": markdown,
        "stats": {
            "chars_in": len(source),
            "chars_out": len(markdown),
            "sections": len(out_sections),
            "bullets": total_bullets,
            "rewritten_bullets": rewritten_bullets,
            "dropped_sections": [s["title"] for s in parsed if s["title"] in style["drop_sections"]],
            "changes": len(changes),
            "pending": len(pending),
        },
        "changes": changes,
        "pending": pending,
        "sections": out_sections,
        "disclaimer": "只重排结构与措辞，不新增数字、不改事实；pending 中的缺口需本人补真实数据。",
    }
