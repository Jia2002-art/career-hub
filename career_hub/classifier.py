"""基于规则与词典的垂直分类：内容类型 / 岗位方向 / 技术栈 / 公司 / 招聘季。

设计原则：所有标签均可解释、可回溯到命中词，不依赖外部模型或网络。
"""

from __future__ import annotations

import re
from typing import Any

from .models import Post

# 内容类型关键词：标题命中权重 2，正文命中权重 1
CONTENT_TYPE_RULES: dict[str, list[str]] = {
    "面经": [
        "面经", "面试", "一面", "二面", "三面", "四面", "HR面", "hr面", "主管面",
        "笔试", "手撕", "八股", "拷打", "面试复盘", "被问到", "问了什么", "面试记录",
        "算法题", "场景题", "项目深挖", "复盘面",
    ],
    "简历": [
        "简历", "模板", "模版", "改简历", "简历点评", "简历排版", "一页简历",
        "简历避坑", "简历经验", "怎么写简历", "项目描述", "实习描述",
    ],
    "实习经历": [
        "实习日记", "实习总结", "实习感受", "实习收获", "实习记录", "实习日常",
        "日常实习", "第一段实习", "实习体验",
    ],
    "项目经历": [
        "项目经历", "项目复盘", "项目介绍", "项目亮点", "从零实现", "手搓",
        "个人项目", "课程项目", "做了个", "搭了个",
    ],
    "秋招流程": [
        "秋招", "春招", "提前批", "投递", "上岸", "offer", "Offer", "时间线",
        "招聘", "笔面", "网申", "转正", "避雷",
    ],
}

# 岗位方向词典
JOB_TRACK_RULES: dict[str, list[str]] = {
    "后端开发": [
        "后端", "服务端", "Java", "Golang", "Go", "C++", "微服务", "高并发",
        "分布式", "Spring", "MySQL", "Redis", "RPC", "gRPC", "消息队列", "Kafka",
    ],
    "前端开发": [
        "前端", "Vue", "React", "TypeScript", "JavaScript", "CSS", "Web",
        "浏览器", "工程化", "Vite", "Next.js", "组件库",
    ],
    "AI应用开发": [
        "AI应用", "AI应用开发", "大模型", "LLM", "Agent", "智能体", "RAG", "LangChain",
        "LangGraph", "Prompt", "Function Calling", "MCP", "多模态", "模型微调",
        "AI Native", "工作流", "DeepAgents",
    ],
    "算法": [
        "算法岗", "机器学习", "深度学习", "CV", "NLP", "推荐系统", "搜索",
        "PyTorch", "TensorFlow", "模型训练", "论文", "扩散模型", "联邦学习",
        "计算机视觉", "自然语言处理",
    ],
    "测试开发": [
        "测试开发", "测开", "QA", "自动化测试", "Pytest", "性能测试",
        "接口测试", "CI/CD", "质量保障",
    ],
    "数据": [
        "数据分析", "数据开发", "数仓", "ETL", "Spark", "Flink", "Hive",
        "SQL", "数据管道", "BI",
    ],
    "客户端": ["Android", "iOS", "Flutter", "移动端", "小程序", "鸿蒙"],
    "产品": ["产品经理", "产品实习", "需求分析", "PRD", "产品规划"],
}

TECH_STACK_TERMS: list[str] = [
    "Python", "Java", "Go", "C++", "C#", "JavaScript", "TypeScript", "Rust", "SQL",
    "Vue", "Vue3", "React", "Next.js", "Vite", "Node.js", "Spring", "Spring Boot",
    "FastAPI", "Django", "Flask", "MySQL", "PostgreSQL", "Redis", "MongoDB",
    "Kafka", "RabbitMQ", "Docker", "Kubernetes", "K8s", "Linux", "Nginx", "Git",
    "PyTorch", "TensorFlow", "LLM", "RAG", "Agent", "LangChain", "LangGraph",
    "MCP", "Prompt", "Function Calling", "SSE", "WebSocket", "asyncio",
    "gRPC", "RPC", "Elasticsearch", "ChromaDB", "FAISS", "Celery", "Pytest",
    "Spark", "Flink", "Flutter", "Android", "iOS", "OCR", "React Native", "Typst",
    "HITL", "幂等", "状态机", "向量检索", "缓存击穿", "限流",
]

COMPANY_TERMS: list[str] = [
    "字节跳动", "字节", "腾讯", "阿里巴巴", "阿里", "美团", "小红书", "百度",
    "京东", "拼多多", "华为", "网易", "蚂蚁集团", "蚂蚁", "快手", "滴滴",
    "哔哩哔哩", "B站", "携程", "微软", "谷歌", "小米", "OPPO", "vivo",
    "商汤", "旷视", "科大讯飞", "米哈游", "得物", "SHEIN", "TikTok",
    "中国移动", "中国电信", "中国联通", "招商银行", "工商银行", "建设银行",
]

# 同一实体的简称归一到规范名，避免统计口径被拆成两项
COMPANY_ALIASES: dict[str, str] = {
    "字节": "字节跳动",
    "阿里": "阿里巴巴",
    "蚂蚁": "蚂蚁集团",
    "B站": "哔哩哔哩",
}

SEASON_PATTERNS: list[str] = [
    r"(?:20\d{2})\s*届",
    r"暑期实习", r"日常实习", r"秋招", r"春招", r"提前批", r"转正", r"校招",
]

# 招聘季归组：把细标签收敛到「实习 / 秋招 / 春招」三个用户视角的桶
SEASON_GROUP_ORDER = ("实习", "秋招", "春招")


def season_group(seasons: list[str]) -> str:
    """按优先级把细粒度 seasons 归到实习 / 秋招 / 春招，未命中则「未标注」。"""
    text = " ".join(seasons or [])
    if "春招" in text:
        return "春招"
    if any(k in text for k in ("秋招", "提前批", "校招")):
        return "秋招"
    if any(k in text for k in ("暑期实习", "日常实习", "实习", "转正")):
        return "实习"
    return "未标注"

OCR_HINTS = ["见图", "看图", "图片", "附图", "图里", "左图", "右图", "截图", "p1", "p2", "P1", "P2", "整理成图"]
AD_HINTS = ["加群", "私信领取", "资料包", "公众号", "付费", "报名联系", "+vx", "加V"]

# 在查询时识别，兼容规则更新前已入库、尚未重新分类的帖子。
PROMOTION_TITLE = re.compile(r"内推[｜|:：]|学员案例|训练营|付费课程", re.IGNORECASE)
PROMOTION_BODY = re.compile(
    r"私信.{0,40}(?:发你|领取|获取|资料|清单|题库|咨询|看匹配)"
    r"|(?:资料包|清单|题库|课程|简历|内推).{0,35}(?:私信|加群|公众号|加微|加V|扫码)"
    r"|(?:加群|公众号|扫码|加微|加V|\+vx).{0,40}(?:领取|获取|资料|课程|咨询)"
    r"|(?:内推码|我们团队.{0,60}在线简历|注册送的额度|一键切换.{0,20}模板)"
    r"|(?:付费咨询|付费课程|报名.{0,20}训练营)",
    re.IGNORECASE | re.DOTALL,
)


def is_promotional_post(post: Post) -> bool:
    """识别明确引流、售卖服务或内推推广，保留正常的面经和求职讨论。"""
    return bool(PROMOTION_TITLE.search(post.title or "") or PROMOTION_BODY.search(post.content or ""))


def _has_term(text: str, term: str) -> bool:
    """中英文混排下的稳健匹配：纯 ASCII 词避免命中长单词内部，中文词容忍空格。"""
    if not text or not term:
        return False
    if re.fullmatch(r"[A-Za-z0-9.\-+/# ]+", term):
        pattern = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
        return re.search(pattern, text, flags=re.IGNORECASE) is not None
    compact_text = re.sub(r"\s+", "", text).lower()
    compact_term = re.sub(r"\s+", "", term).lower()
    return compact_term in compact_text


def _hit_terms(text: str, terms: list[str]) -> list[str]:
    """返回按词典顺序的去重命中词。"""
    hits: list[str] = []
    for term in terms:
        if _has_term(text, term) and term not in hits:
            hits.append(term)
    return hits


def classify_title_and_content(title: str, content: str) -> dict[str, Any]:
    """对单篇文本做分类，返回标签与命中依据（供解释与复核）。"""
    title = title or ""
    content = content or ""
    full = f"{title}\n{content}"

    # 1. 内容类型：标题权重 2，正文权重 1
    scores: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}
    for ctype, words in CONTENT_TYPE_RULES.items():
        title_hits = _hit_terms(title, words)
        body_hits = _hit_terms(content, words)
        scores[ctype] = len(title_hits) * 2 + len(body_hits)
        evidence[ctype] = list(dict.fromkeys(title_hits + body_hits))[:8]

    # 标题直接包含强特征词时优先，避免长正文把类型带偏
    strong_title = [k for k, v in scores.items() if v >= 2 and evidence[k]]
    if "面经" in title or "简历" in title:
        preferred = "面经" if "面经" in title else "简历"
        content_type = preferred
    elif strong_title:
        content_type = max(strong_title, key=lambda k: scores[k])
    else:
        content_type = max(scores, key=lambda k: scores[k]) if max(scores.values()) > 0 else "其他"

    # 2. 岗位方向：标题与正文命中统计，取 top2（>=1 次）
    track_scores: dict[str, int] = {}
    for track, words in JOB_TRACK_RULES.items():
        score = len(_hit_terms(title, words)) * 2 + len(_hit_terms(content, words))
        if score > 0:
            track_scores[track] = score
    job_tracks = [k for k, _ in sorted(track_scores.items(), key=lambda kv: -kv[1])[:2]]
    if not job_tracks:
        job_tracks = ["未分类"]

    tech_stack = _hit_terms(full, TECH_STACK_TERMS)
    companies = list(dict.fromkeys(
        COMPANY_ALIASES.get(c, c) for c in _hit_terms(full, COMPANY_TERMS)
    ))
    seasons = list(dict.fromkeys(
        re.sub(r"\s+", "", m.group(0)) for pat in SEASON_PATTERNS for m in re.finditer(pat, full)
    ))[:6]

    return {
        "content_type": content_type,
        "content_type_scores": scores,
        "content_type_evidence": evidence.get(content_type, []),
        "job_tracks": job_tracks,
        "tech_stack": tech_stack,
        "companies": companies,
        "seasons": seasons,
    }


def assess_quality(post: Post) -> None:
    """标注数据质量风险，尤其是小红书常见的「正文在图片里」。"""
    text_len = len((post.content or "").strip())
    flags: list[str] = []

    if text_len < 80:
        flags.append("正文过短")
    if post.image_count and post.image_count >= 3 and text_len < 250:
        flags.append(f"图片较多({post.image_count})但正文短")
    if any(hint.lower() in (post.content or "").lower() for hint in OCR_HINTS) and text_len < 500:
        flags.append("正文提示内容在图片中")
    if not post.publish_time:
        flags.append("未标注发布时间")
    if any(hint in (post.title + post.content) for hint in AD_HINTS):
        flags.append("疑似引流/广告")

    post.needs_ocr = bool(
        text_len < 120
        or "正文过短" in flags
        or "图片较多" in "".join(flags)
        or "正文提示内容在图片中" in flags
    )
    if post.needs_ocr:
        flags.append("建议补图OCR后再用于素材提炼")
    post.quality_flags = flags


def classify_post(post: Post) -> Post:
    result = classify_title_and_content(post.title, post.content)
    post.content_type = result["content_type"]
    post.job_tracks = result["job_tracks"]
    post.tech_stack = result["tech_stack"]
    post.companies = result["companies"]
    post.seasons = result["seasons"]
    assess_quality(post)
    return post
