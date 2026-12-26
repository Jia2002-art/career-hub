"""简历诊断：可解释规则引擎 + 素材库范例检索。

不依赖大模型，所有结论都能指回具体规则、原文证据与素材库出处。
边界说明：只做写法与口径层面的检查，不判断经历真实性，也不能替代面试官评价。
"""

from __future__ import annotations

import re
from typing import Any

from .classifier import JOB_TRACK_RULES, TECH_STACK_TERMS, _hit_terms
from .extractor import ACTION_WORDS, METRIC_PATTERN
from .models import Snippet
from .store import Store

SECTION_HINTS = ["实习经历", "实习经验", "项目经历", "项目经验", "工作经历", "个人项目", "项目一", "项目二"]
WEAK_PHRASES = ["参与", "协助", "配合", "负责日常", "完成日常", "日常工作", "跟进"]
# 「维护 / 编写 / 部署」属于泛动作，不足以把流水账判为有具体技术方案
STRONG_ACTION_WORDS = [
    "优化", "引入", "接入", "解决", "重构", "落地", "主导", "独立完成", "改造", "构建", "设计", "搭建",
]
BOAST_WORDS = ["精通", "熟练掌握", "熟练使用", "资深"]
FILLER_WORDS = ["熟悉 Office", "熟悉 Windows", "熟悉 Git 基本命令", "熟练使用 Office"]
EXTREME_VALUES = re.compile(r"(百万|千万|亿级|10万\+|十万\+|\d{6,}\s*(?:QPS|并发|万))")
BEFORE_AFTER_HINT = re.compile(r"(从\s*[\d,.]+|降至|提升至|缩短|降低|提高到|→|->)")

BULLET = re.compile(r"^\s*(?:[-*•·]|\d+[.、)]|[①②③④⑤⑥])\s*")


def _split_entries(content: str) -> list[str]:
    """抽出简历中的经历描述条目（忽略标题、联系方式、技能清单）。"""
    entries: list[str] = []
    for raw in (content or "").replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if not line or len(line) < 18:
            continue
        if any(h in line for h in SECTION_HINTS):
            continue
        if re.fullmatch(r"[\s:：|｜\-·/、，,a-zA-Z0-9@.+()（）]+", line):
            continue
        if line.startswith(("姓名", "电话", "邮箱", "教育经历", "专业技能", "自我评价")):
            continue
        is_bullet = bool(BULLET.match(line))
        has_signal = any(w in line for w in ACTION_WORDS) or bool(_hit_terms(line, TECH_STACK_TERMS))
        if (is_bullet or has_signal) and len(line) <= 600:
            entries.append(BULLET.sub("", line).strip())
    return entries


def _find_reference(snippets: list[Snippet], techs: list[str], kind: str = "项目") -> dict[str, Any] | None:
    """按技术栈交集与指标完整度，从素材库检索最相关的写法范例。"""
    candidates = [s for s in snippets if s.kind == kind] or snippets
    best: tuple[float, Snippet] | None = None
    for sn in candidates:
        overlap = len(set(techs) & set(sn.tech_stack))
        score = overlap * 3 + min(len(sn.metrics), 3) + (1 if sn.metrics else 0)
        if best is None or score > best[0]:
            best = (score, sn)
    if not best or best[0] <= 0:
        return None
    sn = best[1]
    return {
        "title": sn.post_title,
        "text": sn.text,
        "metrics": sn.metrics,
        "tech_stack": sn.tech_stack,
        "source_url": sn.source_url,
        "match_score": best[0],
    }


def _issue(rule_id: str, title: str, severity: str, evidence: str,
           suggestion: str, reference: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "rule_id": rule_id, "title": title, "severity": severity,
        "evidence": evidence[:220], "suggestion": suggestion, "reference": reference,
    }


def diagnose(content: str, target_role: str = "", store: Store | None = None,
             max_issues_per_rule: int = 3) -> dict[str, Any]:
    """产出结构化诊断报告。"""
    content = (content or "").replace("\r\n", "\n").strip()
    entries = _split_entries(content)
    snippets = store.load_snippets() if store else []
    tech_freq = store.stats().get("tech_stack", {}) if store else {}

    issues: list[dict[str, Any]] = []
    all_tech = _hit_terms(content, TECH_STACK_TERMS)

    # R07 结构与篇幅
    missing_sections = [h for h in ("实习经历", "项目经历") if h not in content]
    if missing_sections or len(content) < 300 or len(content) > 1600 or len(entries) < 2:
        parts = []
        if missing_sections:
            parts.append("缺少明确的「" + " / ".join(missing_sections) + "」段落标题，HR 与 ATS 难以定位")
        if len(content) < 300:
            parts.append(f"正文仅 {len(content)} 字，信息量偏少")
        if len(content) > 1600:
            parts.append(f"正文 {len(content)} 字，校招/实习简历建议收进 1 页")
        if len(entries) < 2:
            parts.append(f"识别到 {len(entries)} 条经历描述，建议至少 2 条")
        issues.append(_issue(
            "R07", "结构与篇幅", "中",
            f"字数 {len(content)} · 条目 {len(entries)} · 缺失标题 {'/'.join(missing_sections) or '无'}",
            "；".join(parts) + "。建议单栏一页，按「实习经历 / 项目经历」分节。",
        ))

    # R01 量化指标缺失
    no_metric = [e for e in entries if not METRIC_PATTERN.search(e)]
    for e in no_metric[:max_issues_per_rule]:
        techs = _hit_terms(e, TECH_STACK_TERMS)
        ref = _find_reference(snippets, techs)
        issues.append(_issue(
            "R01", "缺少可验证的量化指标", "高", e,
            "补一个本人可复现的前后对比数字（如耗时、QPS、错误率、处理量），并写清测试条件；"
            "没有大流量也可用单机压测或本地复现数据。",
            ref,
        ))

    # R02 弱动作 / 流水账
    weak = [e for e in entries
            if any(p in e for p in WEAK_PHRASES) and not any(w in e for w in STRONG_ACTION_WORDS)]
    for e in weak[:max_issues_per_rule]:
        techs = _hit_terms(e, TECH_STACK_TERMS)
        issues.append(_issue(
            "R02", "流水账表达，个人贡献不清晰", "高", e,
            "改成「场景痛点 → 技术方案 → 可验证结果」的闭环，明确哪一步是你亲手落地的。",
            _find_reference(snippets, techs),
        ))

    # R03 技术锚点不足
    no_tech = [e for e in entries if not _hit_terms(e, TECH_STACK_TERMS)]
    for e in no_tech[:max_issues_per_rule]:
        issues.append(_issue(
            "R03", "缺少可被追问的技术锚点", "中", e,
            "补上具体组件、中间件或实现机制（如 Redis + Lua、联合唯一索引、状态机），"
            "让面试官有东西可深挖，而不是只能问「你做了什么」。",
            _find_reference(snippets, all_tech),
        ))

    # R04 技能夸大
    boast = [w for w in BOAST_WORDS if w in content]
    if boast:
        issues.append(_issue(
            "R04", "技能分级用词过满", "中", "命中：" + " / ".join(boast),
            "按「熟悉 3–5 项核心主栈 / 了解外围组件」分层，只写经得起 15 分钟连环追问的内容。",
        ))

    # R08 凑字数项 / 模板风险
    filler = [w for w in FILLER_WORDS if w in content]
    if filler or "双栏" in content or "截图" in content:
        issues.append(_issue(
            "R08", "凑字数项或模板风险", "低", "命中：" + (" / ".join(filler) or "模板相关表述"),
            "删除与岗位无关的办公软件项；导出单栏矢量 PDF，避免 ATS 解析错行。",
        ))

    # R06 口径一致性
    for e in entries:
        if EXTREME_VALUES.search(e) or (METRIC_PATTERN.search(e) and not BEFORE_AFTER_HINT.search(e)):
            issues.append(_issue(
                "R06", "指标口径需核对", "高", e,
                "确认该数字是本人真实测得、并写清基线/条件（如「128 线程压测下 P95 从 485ms 降至 290ms」）；"
                "避免只写孤立的「提升 50%」或照抄素材库中的极端指标。",
            ))
            break
    # 检测与素材库范例指标高度雷同
    if snippets:
        ref_texts = {(s.metrics[0], s.text[:30]) for s in snippets if s.metrics}
        for e in entries:
            for metric, prefix in ref_texts:
                if metric in e and prefix != e[:30] and metric in ("485ms", "290ms", "225ms", "144ms", "1,000 次"):
                    issues.append(_issue(
                        "R06", "指标疑似与素材库范例雷同", "高", e,
                        f"「{metric}」与素材库中的公开范例一致；如非本人实测，务必替换为自己的真实数据。",
                    ))
                    break

    # R05 岗位匹配度
    target = target_role.strip()
    matched_track = ""
    if target:
        track_hits = {t: len(_hit_terms(target, words)) for t, words in JOB_TRACK_RULES.items()}
        matched_track = max(track_hits, key=lambda k: track_hits[k]) if max(track_hits.values()) > 0 else ""
        if matched_track:
            wanted = [t for t in JOB_TRACK_RULES[matched_track] if t in tech_freq]
            covered = [t for t in wanted if t in all_tech]
            ratio = len(covered) / len(wanted) if wanted else 1.0
            if ratio < 0.4 and wanted:
                missing = [t for t in wanted if t not in all_tech][:6]
                issues.append(_issue(
                    "R05", f"与目标岗位「{matched_track}」技术关键词覆盖偏低", "中",
                    f"覆盖 {len(covered)}/{len(wanted)}（{ratio:.0%}）",
                    "若确有相关经历，补齐主栈关键词并与项目经历一一呼应：" + " / ".join(missing)
                    + "；没有对应经历不要硬塞。",
                ))

    # 可解释评分
    penalty = {"高": 12, "中": 6, "低": 3}
    score = max(0, 100 - sum(penalty[i["severity"]] for i in issues))
    quantified = sum(1 for e in entries if METRIC_PATTERN.search(e))
    return {
        "score": score,
        "score_note": "规则自检分（100 起，高/中/低问题分别扣 12/6/3 分），仅反映写法与口径完整度，非面试官评分。",
        "summary": {
            "chars": len(content),
            "entries": len(entries),
            "quantified_entries": quantified,
            "quantified_ratio": round(quantified / len(entries), 2) if entries else 0.0,
            "tech_stack": all_tech[:20],
            "matched_track": matched_track,
            "issue_count": len(issues),
            "by_severity": {
                s: sum(1 for i in issues if i["severity"] == s) for s in ("高", "中", "低")
            },
        },
        "issues": issues,
        "method": "规则引擎 + 素材库范例检索（不调用大模型，每条结论可回溯到规则与出处）",
    }
