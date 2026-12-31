"""用户画像：手动填写的求职偏好 + 基于收藏的行为建议 + 帖子匹配打分。

设计原则：
- 纯规则匹配，可解释、不调模型：每条命中都带「命中类型 + 标签 + 权重」；
- 画像只用于「标记与高亮」，不改动帖子库原有顺序（是否按匹配排序由展示层决定）；
- 收藏只产生「建议」，不直接改画像；用户采纳后才写入，避免黑箱。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .classifier import season_group
from .models import Post

# 画像字段（顺序即前端展示顺序）
FIELDS = ("target_roles", "tech_stack", "companies", "seasons", "content_types", "keywords")

MAX_ITEMS_PER_FIELD = 20
MAX_KEYWORD_LEN = 30

# 匹配权重：岗位 > 技术栈 = 公司 = 招聘季 > 内容类型 > 关键词
# 同一类命中按 cap 封顶，避免标签多的帖子被无限抬分
WEIGHTS: dict[str, dict[str, int]] = {
    "job_track": {"weight": 4, "cap": 2},
    "tech": {"weight": 2, "cap": 3},
    "company": {"weight": 2, "cap": 2},
    "season": {"weight": 2, "cap": 1},
    "content_type": {"weight": 1, "cap": 1},
    "keyword": {"weight": 1, "cap": 3},
}
SATURATION_RAW = 12  # 原始加权分达到 12 即记为 100%

KIND_LABELS = {
    "job_track": "目标岗位",
    "tech": "技术栈",
    "company": "目标公司",
    "season": "招聘季",
    "content_type": "内容类型",
    "keyword": "关键词",
}

_ROLE_ALIASES: tuple[tuple[str, ...], ...] = (
    ("后端", "服务端", "后台", "后端开发", "java后端", "go后端", "python后端", "c++后端"),
    ("ai应用", "ai应用开发", "大模型应用", "agent", "llm", "aigc", "ai", "智能体", "ai工程"),
    ("算法", "大模型算法", "nlp", "搜广推", "推荐算法", "机器学习", "深度学习"),
    ("前端", "web前端", "前端开发"),
    ("测开", "测试开发", "qa"),
    ("客户端", "android", "ios", "移动端"),
    ("数据", "数据分析", "数据开发", "大数据"),
)
_TECH_ALIASES: tuple[tuple[str, ...], ...] = (
    ("spring boot", "springboot", "spring"),
    ("mysql", "sql"),
    ("redis", "缓存"),
    ("langgraph", "langchain", "agent", "rag", "大模型", "llm"),
    ("python", "fastapi", "pytorch", "django"),
    ("java", "jvm", "juc", "mybatis"),
    ("go", "golang"),
    ("c++", "cpp"),
    ("docker", "k8s", "kubernetes"),
    ("kafka", "rabbitmq", "mq", "消息队列"),
)
_COMPANY_ALIASES: tuple[tuple[str, ...], ...] = (
    ("字节", "字节跳动", "抖音", "bytedance"),
    ("腾讯", "鹅厂", "tencent"),
    ("阿里", "阿里巴巴", "淘天", "阿里云", "钉钉", "alibaba"),
    ("蚂蚁", "蚂蚁集团", "支付宝"),
    ("美团", "meituan"),
    ("华为", "huawei"),
    ("百度", "baidu"),
    ("京东", "jd"),
    ("拼多多", "pdd"),
    ("网易", "netease"),
    ("快手", "kuaishou"),
    ("小红书", "xhs"),
    ("滴滴", "didi"),
    ("小米", "xiaomi"),
    ("携程", "ctrip"),
    ("b站", "哔哩哔哩", "bilibili"),
)


def _norm_key(s: str) -> str:
    return re.sub(r"[\s\-_/·]+", "", str(s or "").strip().lower())


def _expand_aliases(value: str, groups: tuple[tuple[str, ...], ...]) -> set[str]:
    low = str(value or "").strip().lower()
    nk = _norm_key(low)
    out = {low, nk} if low else set()
    for g in groups:
        g_norms = {_norm_key(x) for x in g}
        if nk in g_norms or any(gn and len(gn) >= 2 and (gn in nk or nk in gn) for gn in g_norms):
            for x in g:
                out.add(x.lower())
                out.add(_norm_key(x))
    return {x for x in out if x}


def _match_against_tags_or_text(
    pref_item: str,
    post_tags: list[str],
    title_low: str,
    body_low: str,
    groups: tuple[tuple[str, ...], ...],
) -> tuple[bool, bool]:
    """返回 (是否命中, 是否标题直击)。支持归一化、同义词扩展与正文兜底。"""
    aliases = _expand_aliases(pref_item, groups)
    if not aliases:
        return False, False
    title_nk = _norm_key(title_low)
    in_title = any((len(a) >= 2 and (a in title_low or a in title_nk)) for a in aliases)
    for tag in post_tags:
        tn = _norm_key(tag)
        if tn in aliases or any(len(a) >= 2 and (a in tn or tn in a) for a in aliases):
            return True, in_title
    if in_title:
        return True, True
    if any(len(a) >= 2 and a in body_low for a in aliases):
        return True, False
    return False, False

_FIXED_SEASONS = ("春招", "秋招", "实习")


def normalize_season(value: str) -> str:
    """把画像里的招聘季统一到 春招 / 秋招 / 实习 三组，与帖子 season_group 口径一致。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if "春招" in text:
        return "春招"
    if any(k in text for k in ("秋招", "提前批", "校招")):
        return "秋招"
    if any(k in text for k in ("实习", "转正")):
        return "实习"
    return text


def _clean_list(value: Any, limit: int = MAX_ITEMS_PER_FIELD, max_len: int = 40) -> list[str]:
    """清洗画像字段：支持字符串（按逗号/顿号/分号/换行拆分）或列表，去空、去重、封顶。"""
    if isinstance(value, str):
        value = re.split(r"[,，、;；\n]", value)
    if not isinstance(value, (list, tuple, set)):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in value:
        text = str(item).strip()[:max_len]
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= limit:
            break
    return out


@dataclass
class Profile:
    target_roles: list[str] = field(default_factory=list)
    tech_stack: list[str] = field(default_factory=list)
    companies: list[str] = field(default_factory=list)
    seasons: list[str] = field(default_factory=list)
    content_types: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Profile":
        data = data or {}
        cleaned = {
            f: _clean_list(
                data.get(f),
                max_len=MAX_KEYWORD_LEN if f == "keywords" else 40,
            )
            for f in FIELDS
        }
        cleaned["seasons"] = [s for s in (normalize_season(v) for v in cleaned["seasons"]) if s]
        # 招聘季归一后可能重复，再去一次重
        seen: set[str] = set()
        seasons: list[str] = []
        for s in cleaned["seasons"]:
            if s not in seen:
                seen.add(s)
                seasons.append(s)
        cleaned["seasons"] = seasons
        return cls(**cleaned, updated_at=str(data.get("updated_at") or ""))

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {f: list(getattr(self, f)) for f in FIELDS}
        d["updated_at"] = self.updated_at
        return d

    @property
    def is_empty(self) -> bool:
        return not any(getattr(self, f) for f in FIELDS)


def match_post(post: Post, profile: Profile) -> dict[str, Any]:
    """计算一篇帖子的画像匹配度（同义词 + 归一化 + 标题加权，规则可解释）。

    返回：{matched, score(原始加权分), percent(0-100), level(强/中/弱), hits:[{kind, kind_label, label, weight}]}
    """
    if profile.is_empty:
        return {"matched": False, "score": 0, "percent": 0, "level": "", "hits": []}

    title_low = (post.title or "").lower()
    body_low = (post.content or "").lower()
    haystack = title_low + "\n" + body_low

    raw_hits: list[tuple[str, str, int]] = []
    for pref in profile.target_roles:
        hit, in_title = _match_against_tags_or_text(pref, list(post.job_tracks), title_low, body_low, _ROLE_ALIASES)
        if hit:
            raw_hits.append(("job_track", pref, 1 if in_title else 0))
    for pref in profile.tech_stack:
        hit, in_title = _match_against_tags_or_text(pref, list(post.tech_stack), title_low, body_low, _TECH_ALIASES)
        if hit:
            raw_hits.append(("tech", pref, 1 if in_title else 0))
    for pref in profile.companies:
        hit, in_title = _match_against_tags_or_text(pref, list(post.companies), title_low, body_low, _COMPANY_ALIASES)
        if hit:
            raw_hits.append(("company", pref, 1 if in_title else 0))
    sg = season_group(post.seasons)
    if sg in profile.seasons:
        raw_hits.append(("season", sg, 0))
    if post.content_type in profile.content_types:
        raw_hits.append(("content_type", post.content_type, 0))
    for kw in profile.keywords:
        kl = kw.lower()
        if kl in haystack:
            raw_hits.append(("keyword", kw, 1 if kl in title_low else 0))

    # 同类命中按 cap 封顶，标题直击优先
    raw_hits.sort(key=lambda x: x[2], reverse=True)
    hits: list[dict[str, Any]] = []
    used: Counter[str] = Counter()
    for kind, label, bonus in raw_hits:
        if used[kind] >= WEIGHTS[kind]["cap"]:
            continue
        used[kind] += 1
        hits.append({
            "kind": kind,
            "kind_label": KIND_LABELS[kind],
            "label": label,
            "weight": WEIGHTS[kind]["weight"] + bonus,
        })

    score = sum(h["weight"] for h in hits)
    percent = min(100, round(score * 100 / SATURATION_RAW)) if score else 0
    if score == 0:
        level = ""
    elif percent >= 66:
        level = "强"
    elif percent >= 33:
        level = "中"
    else:
        level = "弱"
    return {
        "matched": score > 0,
        "score": score,
        "percent": percent,
        "level": level,
        "hits": hits,
    }


def options_from_posts(posts: list[Post]) -> dict[str, list[dict[str, Any]]]:
    """从库内帖子聚合可选项（带出现次数），供画像页点选。"""
    counters: dict[str, Counter[str]] = {
        "target_roles": Counter(t for p in posts for t in p.job_tracks if t and t != "未分类"),
        "tech_stack": Counter(t for p in posts for t in p.tech_stack if t),
        "companies": Counter(c for p in posts for c in p.companies if c),
        "content_types": Counter(p.content_type for p in posts if p.content_type),
    }
    out: dict[str, list[dict[str, Any]]] = {}
    for key, ctr in counters.items():
        out[key] = [
            {"value": v, "count": n}
            for v, n in sorted(ctr.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
    out["seasons"] = [{"value": s, "count": 0} for s in _FIXED_SEASONS]
    return out


def suggest_from_favorites(
    posts: list[Post], favorite_fps: list[str], profile: Profile
) -> dict[str, Any]:
    """按收藏帖聚合偏好建议：只返回「还没加进画像」的项，按收藏中出现次数降序。"""
    fav_set = set(favorite_fps)
    picked = [p for p in posts if p.fingerprint in fav_set]
    counters: dict[str, Counter[str]] = {
        "target_roles": Counter(t for p in picked for t in p.job_tracks if t and t != "未分类"),
        "tech_stack": Counter(t for p in picked for t in p.tech_stack if t),
        "companies": Counter(c for p in picked for c in p.companies if c),
        "seasons": Counter(
            sg for p in picked if (sg := season_group(p.seasons)) and sg != "未标注"
        ),
        "content_types": Counter(p.content_type for p in picked if p.content_type),
    }
    out: dict[str, Any] = {"favorites_count": len(picked)}
    for key, ctr in counters.items():
        current = set(getattr(profile, key))
        out[key] = [
            {"value": v, "count": n}
            for v, n in sorted(ctr.items(), key=lambda kv: (-kv[1], kv[0]))
            if v and v not in current
        ]
    out["keywords"] = []
    return out


def profile_summary(profile: Profile) -> str:
    """一句话画像摘要（CLI / MCP 展示用）。"""
    parts: list[str] = []
    labels = {
        "target_roles": "目标岗位",
        "tech_stack": "技术栈",
        "companies": "目标公司",
        "seasons": "招聘季",
        "content_types": "内容类型",
        "keywords": "关键词",
    }
    for f in FIELDS:
        vals = getattr(profile, f)
        if vals:
            parts.append(f"{labels[f]}：{' / '.join(vals)}")
    return " · ".join(parts) if parts else "（空）"
