"""截屏识别：抓取当前屏幕 → 本地离线 OCR → 从文本启发式抽取投递字段。

只在本机处理，不上传图片；识别结果是草稿，需要用户在「投递追踪」里核对确认。
抽取规则面向招聘页面/邮件/聊天截图里的显式字段（公司、岗位、渠道、投递日期），
抽不到就留空让用户补，不硬猜。
"""

from __future__ import annotations

import ctypes
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .ocr import OcrUnavailable, ocr_image_path

ROOT = Path(__file__).resolve().parents[1]
CAPTURE_DIR = ROOT / "data" / "captures"
KEEP_CAPTURES = 20

# 常见公司名（用于在正文里直接命中；可按需在 DB 中已有公司之上叠加）
KNOWN_COMPANIES = [
    "字节跳动", "腾讯", "阿里巴巴", "阿里云", "蚂蚁集团", "蚂蚁", "美团", "京东", "百度", "网易", "拼多多",
    "快手", "华为", "小米", "OPPO", "vivo", "荣耀", "滴滴", "携程", "哔哩哔哩", "B站", "米哈游", "小红书",
    "知乎", "微博", "蔚来", "理想汽车", "小鹏汽车", "比亚迪", "宁德时代", "中国平安", "招商银行",
    "工商银行", "建设银行", "农业银行", "中国银行", "交通银行", "兴业银行", "中信银行", "邮储银行",
    "中兴", "联想", "海康威视", "大疆", "科大讯飞", "商汤", "旷视", "微软", "亚马逊", "苹果", "特斯拉",
    "中国移动", "中国联通", "中国电信", "国家电网", "南方电网", "中国石化", "中国石油", "中国建筑",
    "中建", "中铁", "中国中车", "一汽", "东风", "奇瑞", "吉利", "长城汽车", "上汽", "广汽", "用友",
    "金蝶", "浪潮", "新华三", "同花顺", "东方财富", "恒生电子", "金山", "WPS", "金山办公", "贝壳",
    "贝壳找房", "货拉拉", "满帮", "得物", "唯品会", "携程旅行", "去哪儿", "同程", "58同城", "360",
    "奇虎360", "完美世界", "莉莉丝", "鹰角", "叠纸", "库洛", "网易游戏", "腾讯游戏", "小红书科技",
    "顺丰", "菜鸟", "钉钉", "飞书", "企业微信", "高德", "高德地图", "百度地图", "寒武纪", "地平线",
    "月之暗面", "智谱", "MiniMax", "百川智能", "零一万物", "深度求索", "DeepSeek", "商汤科技",
]

CHANNEL_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("BOSS直聘", ("boss直聘", "boss", "直聘")),
    ("牛客", ("牛客", "nowcoder")),
    ("实习僧", ("实习僧",)),
    ("猎聘", ("猎聘",)),
    ("智联招聘", ("智联",)),
    ("前程无忧", ("前程无忧", "51job")),
    ("拉勾", ("拉勾",)),
    ("内推", ("内推",)),
    ("邮件", ("邮件", "邮箱")),
    ("官网", ("官网", "官方招聘", "校招官网", "招聘官网", "校园招聘")),
]

POS_WORDS = (
    "实习", "工程师", "开发", "算法", "前端", "后端", "全栈", "测试", "运维", "数据分析", "数据科学",
    "产品经理", "产品运营", "运营", "管培", "研究员", "研究", "客户端", "架构", "机器学习", "大模型",
    "agent", "java", "go", "python", "c++", "ios", "android", "安全", "嵌入式", "硬件", "策划", "编辑",
)

NOISE_LINE = (
    "职位详情", "岗位详情", "职位描述", "岗位职责", "职位要求", "任职要求", "工作职责", "岗位介绍",
    "公司介绍", "公司简介", "立即投递", "投递简历", "收藏", "分享", "举报", "查看更多", "展开全部",
    "招聘官网", "校园招聘", "社会招聘", "登录", "注册", "首页", "消息", "我的", "搜索", "筛选",
    "工作地点", "薪资范围", "经验要求", "学历要求", "招聘人数", "发布时间", "截止时间",
)

DATE_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")


def _foreground_window_rect() -> tuple[int, int, int, int] | None:
    """当前前台窗口在虚拟屏幕坐标系里的矩形 (left, top, right, bottom)；拿不到返回 None。"""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        got = False
        try:
            # DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS=9) 不含阴影边框，更准
            hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)
            )
            got = hr == 0
        except Exception:
            got = False
        if not got:
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 400 or h < 300:
            return None
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return None


def grab_screen(save_dir: Path = CAPTURE_DIR, window_only: bool = True) -> Path:
    """抓取当前屏幕并保存为 PNG，自动只保留最近 KEEP_CAPTURES 张。

    window_only=True 时只裁剪「当前前台窗口」区域（避免其他窗口文字污染识别）；
    拿不到窗口矩形时退回整屏。
    """
    try:
        from PIL import Image, ImageGrab
    except Exception as exc:  # pragma: no cover - 环境相关
        raise RuntimeError("缺少 Pillow，无法截屏") from exc
    img = ImageGrab.grab(all_screens=True)
    if window_only and os.name == "nt":
        rect = _foreground_window_rect()
        if rect:
            try:
                user32 = ctypes.windll.user32
                vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
                vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
                left, top, right, bottom = rect
                box = (
                    max(0, left - vx), max(0, top - vy),
                    min(img.width, right - vx), min(img.height, bottom - vy),
                )
                if box[2] - box[0] >= 300 and box[3] - box[1] >= 200:
                    img = img.crop(box)
            except Exception:
                pass
    save_dir.mkdir(parents=True, exist_ok=True)
    path = save_dir / f"capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    img.convert("RGB").save(path, "PNG")
    files = sorted(save_dir.glob("capture_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP_CAPTURES:]:
        try:
            old.unlink()
        except OSError:
            pass
    return path


def _clean_company(text: str) -> str:
    cand = text.strip().strip("：:，,。.、|｜-— ")
    cand = re.sub(
        r"^(?:感谢您?的?关注|感谢您?关注|感谢您?应聘|感谢您?投递|感谢您?申请|感谢您?选择|"
        r"欢迎关注|欢迎加入|欢迎加入我们|加入我们|加入|关于|来自|投递|应聘|所属|公司名称|企业名称|公司|企业|致)"
        r"[:：\s]*",
        "",
        cand,
    )
    cand = re.sub(r"(招聘官网|校园招聘|社会招聘|招聘|校招|内推).*$", "", cand)
    cand = cand.strip("：:，,。.、|｜-— ")
    if len(cand) < 2 or len(cand) > 24:
        return ""
    if all(ch in "0123456789-—/ " for ch in cand):
        return ""
    return cand


def _clean_position(text: str) -> str:
    cand = text.strip().strip("：:，,。.、|｜-— ")
    cand = re.sub(r"^(热招|急招|推荐|最新|职位|岗位|应聘|投递)[:：\s]*", "", cand)
    # 截断明显不是岗位名的尾巴（城市/薪资/日期/标签）
    cand = re.split(r"\s{2,}|\||｜| · |\s+·\s+|（?20\d{2}|\d+\s*[-~]\s*\d+\s*[kK]", cand)[0].strip()
    if len(cand) < 2 or len(cand) > 26:
        return ""
    return cand


def _extract_company(text: str, known: list[str]) -> str:
    m = re.search(r"(?:公司|企业|公司名称|企业名称|用人单位|雇主|所属公司)\s*[:：]\s*([^\n，,;；|]{2,24})", text)
    if m:
        cand = _clean_company(m.group(1))
        if cand:
            return cand
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    # 页面上通常前几行就是公司名，优先在前 6 行里找
    head = "\n".join(lines[:6])
    for name in sorted(set(known), key=len, reverse=True):
        if name and name in head:
            return name
    for name in sorted(set(known), key=len, reverse=True):
        if name and name in text:
            return name
    # 邮件写法：「来自要务科技的面试邀请」「感谢关注要务科技！」
    for pat in (
        r"来自\s*([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,20}?)\s*的\s*(?:面试|笔试|录用|测评|感谢|通知|邀请|offer)",
        r"(?:关注|应聘|加入|推荐)\s*([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,16}?(?:科技|集团|网络|信息|软件|数据|智能|电子|银行|证券|实验室|研究院|公司))",
    ):
        m = re.search(pat, text, re.I)
        if m:
            cand = _clean_company(m.group(1))
            if cand and not any(w in cand for w in ("招聘", "求职", "面试", "简历", "实习", "岗位", "职位", "感谢", "您")):
                return cand
    for m in re.finditer(
        r"([\u4e00-\u9fa5A-Za-z0-9（）()·]{2,16}?(?:股份有限公司|有限责任公司|有限公司|集团|网络科技|信息技术|信息科技|软件|银行|证券|研究院|实验室|科技))",
        text,
    ):
        cand = _clean_company(m.group(1))
        if cand and not any(w in cand for w in ("招聘", "求职", "面试", "简历", "实习", "岗位", "职位")):
            return cand
    return ""


def _extract_position(text: str) -> str:
    for m in re.finditer(
        r"(?:应聘岗位|投递岗位|招聘岗位|岗位名称|职位名称|招聘职位|岗位|职位)\s*[:：]\s*([^\n]{2,30})", text
    ):
        cand = _clean_position(m.group(1))
        if cand and not any(w in cand for w in ("详情", "描述", "职责", "要求", "介绍")):
            return cand
    # 邮件/通知正文里的岗位常写成「就<岗位>职位安排面试」「<岗位>岗位的面试」，
    # 且 OCR 会把长句折行（如「职位安\n排一次面试」），所以压掉空白在整段里找。
    compact = re.sub(r"\s+", "", text)
    sentence_patterns = (
        r"(?:就|应聘|申请|投递|面试|担任|入职|录用为|加入)(?:的|了)?(?:咱们|我们|我司|公司)?"
        r"([A-Za-z0-9\u4e00-\u9fa5+/#\-]{2,22}?)(?:职位|岗位|一职)",
        r"(?:应聘|申请|投递)(?:了)?(?:咱们|我们|我司|公司)?([A-Za-z0-9\u4e00-\u9fa5+/#\-]{2,22}?)"
        r"(?:职位|岗位)(?:的)?(?:面试|邀约|安排|笔试|测评|通知)",
        r"([A-Za-z0-9\u4e00-\u9fa5+/#\-]{2,22}?)(?:职位|岗位)(?:的)?(?:面试|邀约|安排|笔试|测评)",
    )
    for pat in sentence_patterns:
        for m in re.finditer(pat, compact):
            cand = _clean_position(m.group(1))
            low = cand.lower()
            if not cand:
                continue
            if not any(w in low for w in POS_WORDS):
                continue
            if any(w in cand for w in ("欢迎", "感谢", "联系", "咨询", "了解", "关注", "安排", "参加", "是否", "我们", "您")):
                continue
            return cand
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    best = ""
    best_score = 0
    for line in lines:
        if len(line) > 34 or len(line) < 2:
            continue
        if any(n in line for n in NOISE_LINE):
            continue
        low = line.lower()
        score = 0
        if any(w in low for w in POS_WORDS):
            score += 2
        if "实习" in line or "校招" in line:
            score += 1
        if any(w in line for w in ("招聘", "公司", "大学", "学院", "简历", "投递", "面试", "笔试")):
            score -= 2
        if re.search(r"\d+\s*[-~]\s*\d+\s*[kK]", line):
            score -= 2
        if re.fullmatch(r"[\d\s\-~/]+", line):
            score -= 3
        if score >= 2 and score > best_score:
            best, best_score = line, score
    return _clean_position(best) if best else ""


def _extract_channel(text: str) -> str:
    low = text.lower()
    for label, hints in CHANNEL_PATTERNS:
        if any(h in low for h in hints):
            return label
    return ""


def _parse_date_str(s: str, today: date) -> str:
    m = DATE_RE.search(s)
    if not m:
        return ""
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return ""
    # 排除离谱年份与未来日期（招聘页面里未来的日期多半是截止时间/有效期）
    if d.year < 2023 or d > today + timedelta(days=1):
        return ""
    return d.isoformat()


def _extract_date(text: str, today: date) -> str:
    for m in re.finditer(
        r"(?:投递时间|投递日期|申请时间|申请日期|简历投递时间|投递于)\s*[:：]?\s*([^\n]{6,14})", text
    ):
        d = _parse_date_str(m.group(1), today)
        if d:
            return d
    for m in DATE_RE.finditer(text):
        d = _parse_date_str(m.group(0), today)
        if d:
            return d
    return today.isoformat()


# ---------------------------------------------------------------------------
# 状态变化信号：截图可能不是新投递，而是之前投递的状态更新
# （初筛通过 / 笔试或面试邀约 / Offer / 未通过等）。这里只做规则识别，
# 结果只是「建议动作」，必须经用户在「投递追踪」里确认后才会改动已有投递。
# ---------------------------------------------------------------------------

STAGE_SIGNAL_LABELS = {
    "screening": "初筛通过",
    "written": "笔试",
    "interview1": "一面",
    "interview2": "二面",
    "final": "终面/HR 面",
    "offer": "Offer",
}

# 邀约类信号：只代表「约你去考/面」，不代表这一轮已经通过。
INVITE_SIGNAL_LABELS = {
    "written": "笔试邀约",
    "interview1": "一面邀约",
    "interview2": "二面邀约",
    "final": "终面邀约",
}

_DATE_FULL_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
_TIME_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")


def _extract_interview_when(text: str) -> str:
    """从邀约文本里抽面试/笔试时间，返回 'YYYY-MM-DD HH:MM'（缺哪部分就只留哪部分，全无给空串）。"""
    compact = text or ""
    day = ""
    hm = ""
    # 「面试时间：2026-12-30 14:00」或「面试日期：2026年12月29日」
    for m in re.finditer(r"面试(?:日期|时间|安排)?\s*[:：]\s*", compact):
        tail = compact[m.end():m.end() + 40]
        d = _DATE_FULL_RE.search(tail[:16])
        if d and not day:
            try:
                day = date(int(d.group(1)), int(d.group(2)), int(d.group(3))).isoformat()
            except ValueError:
                pass
        t = re.match(r"(?:20\d{2}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}[日号]?\s*)?(\d{1,2})\s*[:：]\s*(\d{2})", tail)
        if t and not hm:
            hh, mm = int(t.group(1)), int(t.group(2))
            if 0 <= hh < 24 and 0 <= mm < 60:
                hm = f"{hh:02d}:{mm:02d}"
    if not day:
        # 日历行「12月29日 (周二) 16:00 - 16:30」
        m = re.search(r"(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*[日号]?", compact)
        if m and re.search(r"\d{1,2}:\d{2}", compact):
            year = date.today().year
            try:
                candidate = date(year, int(m.group(1)), int(m.group(2)))
                if (date.today() - candidate).days > 180:  # 明显是去年的日期 → 顺延到明年
                    candidate = candidate.replace(year=year + 1)
                day = candidate.isoformat()
            except ValueError:
                pass
    if not hm:
        m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})\s*(?:[-~—–至]\s*\d{1,2}\s*[:：]\s*\d{2})?", compact)
        if m and ("面试" in compact or "笔试" in compact or "测评" in compact):
            hh, mm = int(m.group(1)), int(m.group(2))
            if 0 <= hh < 24 and 0 <= mm < 60:
                hm = f"{hh:02d}:{mm:02d}"
    return " ".join(x for x in (day, hm) if x)


def _pass_round(round_pat: str) -> str:
    """「通过/过了 + 某轮」或「某轮 + 通过」两种语序。"""
    return (
        rf"(?:已?通过|通过了?|过了?)了?[—\-~·\s]{{0,3}}(?:{round_pat})"
        rf"|(?:{round_pat})[—\-~·\s]{{0,3}}(?:已)?通过"
    )


# 未通过类：命中任意一条即视为「未通过」信号（优先于阶段判断）
_REJECT_RE = re.compile(
    r"未通过|没通过|没有通过|未能通过|不予通过|"
    r"很遗憾|遗憾地|十分遗憾|非常遗憾|遗憾的通知|"
    r"感谢信|"
    r"不合适|暂不合适|不太匹配|不匹配|未能匹配|"
    r"人才库|"
    r"不再推进|无法推进|终止流程|流程终止|流程结束|"
    r"已招满|岗位关闭|职位关闭|停止招聘|"
    r"婉拒|未能进入下一轮|未能进入|止步"
)

# 结果推进类：已确认通过/拿到。阶段语义 = 「已通过该阶段」，
# 所以「一面通过」推进到一面，不是二面；「进入二面」属于邀约，不在这里。
_ADVANCE_RULES: list[tuple[str, list[str]]] = [
    ("offer", [
        r"(?:获得|拿到|收到|荣获|已获取)[^。！？\n]{0,10}?(?:offer|录用|意向书|意向函)",
        r"录用(?:通知|函|意向)|已录用|同意录用|拟录用|录用你|正式录用|意向书|"
        r"(?:接受|签|发放|确认)[^。！？\n]{0,4}offer|offer\s*(?:letter|已发|已批|已确认)",
    ]),
    ("final", [
        _pass_round(r"终面|终试|hr\s*面|综合面|总监面|合伙人面|boss\s*面"),
    ]),
    ("interview2", [
        _pass_round(r"二面|复试|二轮面试|第二轮(?:技术)?面试|交叉面"),
    ]),
    ("interview1", [
        _pass_round(r"一面|初试|第一轮(?:技术)?面试|技术面|专业面"),
    ]),
    ("written", [
        _pass_round(r"笔试|在线测评|测评|在线考试|机考|(?<![A-Za-z])OA(?![A-Za-z])"),
    ]),
    ("screening", [
        r"初筛|简历(?:已)?(?:筛选|评估)?通过|通过简历|通过筛选|筛选通过|简历合格|进入下一轮",
    ]),
]

# 邀约类：对方约你参加下一轮（尚未发生），不改变已通过阶段。
# 同样按越靠后的阶段越优先；具体轮次优先于泛泛的「面试」。
_INVITE_RULES: list[tuple[str, list[str]]] = [
    ("final", [
        r"终面|终试|hr\s*面|hr\s*面试|综合面|总监面|合伙人面|boss\s*面",
    ]),
    ("interview2", [
        r"二面|复试|第二轮(?:技术)?面试|二轮面试|交叉面",
    ]),
    ("written", [
        r"笔试邀[请约]|测评邀[请约]|测评通知|笔试通知|在线笔试|在线测评|在线考试|"
        r"(?:参加|安排|邀[请约])[^。！？\n]{0,8}?(?:笔试|测评|机考)|(?<![A-Za-z])OA(?![A-Za-z])",
    ]),
    ("interview1", [
        r"面试邀[请约]|面试通知|面试安排|"
        r"(?:邀[请约]|安排|预约|进入|参加)[^。！？\n]{0,10}?面试",
    ]),
]


def detect_status_signal(text: str) -> dict[str, str]:
    """从识别文本里判断是否是「已有投递的状态变化」。

    返回 {action, stage, label, keyword, when}：
    - action: 'advance'（已通过/拿到 → 推进阶段）/ 'invite'（邀约，记一条待办，不改已通过阶段）
      / 'fail'（未通过）/ ''（没识别到状态变化，按新投递处理）
    - stage: action 为 advance/invite 时的目标阶段 key（与 applications.STAGE_KEYS 一致）
    - label: 给人看的信号文案；keyword: 命中的原文片段；when: 邀约时间（无则空串）
    """
    compact = re.sub(r"\s+", "", text or "")
    m = _REJECT_RE.search(compact)
    if m:
        return {"action": "fail", "stage": "", "label": "未通过", "keyword": m.group(0), "when": ""}
    for stage, patterns in _ADVANCE_RULES:
        for pat in patterns:
            mm = re.search(pat, compact, re.I)
            if mm:
                return {
                    "action": "advance",
                    "stage": stage,
                    "label": STAGE_SIGNAL_LABELS[stage],
                    "keyword": mm.group(0),
                    "when": "",
                }
    for stage, patterns in _INVITE_RULES:
        for pat in patterns:
            mm = re.search(pat, compact, re.I)
            if mm:
                return {
                    "action": "invite",
                    "stage": stage,
                    "label": INVITE_SIGNAL_LABELS[stage],
                    "keyword": mm.group(0),
                    "when": _extract_interview_when(text or ""),
                }
    return {"action": "", "stage": "", "label": "", "keyword": "", "when": ""}


def extract_fields(text: str, known_companies: list[str] | None = None,
                   today: date | None = None) -> dict[str, str]:
    """从识别文本里抽取 公司/岗位/渠道/投递日期（抽不到给空串，日期默认今天）。"""
    today = today or date.today()
    raw = text or ""
    known = list(KNOWN_COMPANIES)
    for name in known_companies or []:
        name = (name or "").strip()
        if name and name not in known:
            known.append(name)
    return {
        "company": _extract_company(raw, known),
        "position": _extract_position(raw),
        "channel": _extract_channel(raw),
        "applied_at": _extract_date(raw, today),
    }


def capture_and_extract(text: str | None = None, known_companies: list[str] | None = None,
                        save_dir: Path = CAPTURE_DIR, today: date | None = None) -> dict[str, Any]:
    """抓屏（或直接给 text）→ OCR → 抽字段。返回 fields + 文本 + 截图路径。"""
    capture_path = ""
    ocr_info: dict[str, Any] = {}
    if not text:
        path = grab_screen(save_dir)
        capture_path = str(path)
        ocr_info = ocr_image_path(path)
        text = ocr_info.get("text", "")
    fields: dict[str, Any] = dict(extract_fields(text, known_companies=known_companies, today=today))
    fields["capture"] = capture_path
    fields["lines"] = ocr_info.get("lines") if ocr_info else len([l for l in text.splitlines() if l.strip()])
    fields["elapsed"] = ocr_info.get("elapsed", 0)
    fields["text"] = text
    fields["signal"] = detect_status_signal(text)
    return fields


__all__ = [
    "CAPTURE_DIR", "KNOWN_COMPANIES", "OcrUnavailable", "capture_and_extract",
    "detect_status_signal", "extract_fields", "grab_screen",
]
