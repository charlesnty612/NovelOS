"""Zero-LLM curated 2026 web-novel tracks and public Bing News RSS trend fetcher."""

from __future__ import annotations

import html
import re
import sqlite3
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx

CURATED_TRENDS: list[dict[str, Any]] = [
    # 番茄男频 (5)
    {
        "platform": "番茄男频",
        "category": "悬疑脑洞",
        "golden_finger": "改写折子戏词篡改现实规则",
        "genre": "中式民俗 · 规则怪谈",
        "title": "改写折子戏词篡改现实规则 + 中式民俗 · 规则怪谈",
        "tags": "规则怪谈,中式民俗,无限流,改写规则",
        "heat_score": 96,
        "hook_formula": "前300字直抛致命规则悖论；第1章主角冷静识破假规则并改写戏词反杀抢生机，第2章揭示副本隐藏阵营，第3章落下更高维诡异钩子。",
        "pitfalls": "切忌堆砌空洞恐怖形容词；每条规则必须前后自洽、可被逻辑利用，避免强行降智。",
        "sample_idea": "主角继承一座夜半收尸的废弃戏院，发现每晚唱出的折子戏都会篡改现实规则；他必须一边合规登台保命，一边反向改写戏词猎杀规则源头。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "番茄男频",
        "category": "都市脑洞",
        "golden_finger": "缝合影子替死并反噬原主",
        "genre": "都市高武 · 反差职业",
        "title": "缝合影子替死并反噬原主 + 都市高武 · 反差职业",
        "tags": "都市高武,异能觉醒,身份反差,短剧化快节奏",
        "heat_score": 95,
        "hook_formula": "普通社畜/冷门手艺人身份开局即遭高武世界降维打击；第1章亮出缝影异能当众反制，第3章引出城市级异常势力招揽或通缉。",
        "pitfalls": "憋屈剧情严禁超过2章；高武升级别靠干巴巴报境界数值，要用可见的破坏力与在场众人反应兑现。",
        "sample_idea": "在灵能都市开了十年深夜修鞋铺的聋哑学徒，其实觉醒了「缝合影子」异能——谁踩过他的门槛，影子便能替他挡死或反噬原主。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "番茄男频",
        "category": "科幻末世",
        "golden_finger": "提前72小时重生+可进化地下方舟",
        "genre": "极端灾变 · 末世囤货基建",
        "title": "提前72小时重生+可进化地下方舟 + 极端灾变 · 末世囤货基建",
        "tags": "末世囤货,庇护所基建,极温灾变,经营爽感",
        "heat_score": 92,
        "hook_formula": "重生倒计时直切扫货与加固安全屋，给出鲜明阶层与物资对比；第3章极端灾变准时降临，昔日背叛者敲门求救遭冷酷反击。",
        "pitfalls": "别写流水账采购清单；每一次囤货与基建都要绑定后续具体危机用途与邻居/阵营博弈。",
        "sample_idea": "极寒红雾降临前72小时重生，主角放弃常规超市，买断废弃地铁防空洞与小型地热发电站，打造唯一四季如春的地下方舟。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "番茄男频",
        "category": "反套路脑洞",
        "golden_finger": "地府合规审计系统（抓违规强收罚金）",
        "genre": "职场反套路 · 诡异修仙整顿",
        "title": "地府合规审计系统（抓违规强收罚金） + 职场反套路 · 诡异修仙整顿",
        "tags": "反套路,职业错位,黑色幽默,整顿流",
        "heat_score": 91,
        "hook_formula": "用冷幽默把现代合规、审计、劳务合同塞进诡异副本或宗门体系；前3章主角以「制度漏洞」逼得恶灵/长老赔钱倒贴并破防。",
        "pitfalls": "玩梗要服务于实际冲突解决，不能只靠网络热词堆段子；主角本人须冷静克制、一本正经。",
        "sample_idea": "前互联网合规总监死后被抓去地府阴司当实习判官，第一天就查出黑白无常虚报拘魂加班费，顺藤摸瓜掀翻整条轮回灰色产业链。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "番茄男频",
        "category": "游戏现实",
        "golden_finger": "看见副本报错日志（卡Bug提取词条）",
        "genre": "全球游戏入侵现实",
        "title": "看见副本报错日志（卡Bug提取词条） + 全球游戏入侵现实",
        "tags": "词条,游戏入侵,卡Bug,系统博弈",
        "heat_score": 94,
        "hook_formula": "全服公告降临，众人盲选主流职业时，主角靠报错日志提取隐藏词条；前3章完成首个逆天机制联动抢走全球首杀。",
        "pitfalls": "禁止满屏机械属性面板水字数；每项词条变化必须在下一场实战交锋中立刻转化为翻盘动作。",
        "sample_idea": "全球降临死亡RPG前夜，主角发现自己能看见副本的「报错日志」，专挑官方未修复的底层漏洞，提取隐藏词条用1级木剑刷爆S级守门Boss。",
        "source": "curated",
        "published_at": "2026-12",
    },
    # 起点男频 (5)
    {
        "platform": "起点男频",
        "category": "幻想修仙",
        "golden_finger": "给天骄放灵根分期贷（突破十倍返还）",
        "genre": "爆梗反套路 · 宗门修仙",
        "title": "给天骄放灵根分期贷（突破十倍返还） + 爆梗反套路 · 宗门修仙",
        "tags": "爆梗修仙,投资返还,反套路,十二天王风向",
        "heat_score": 96,
        "hook_formula": "用清奇视角解构苦大仇深修仙套路，开局立住讨喜又带点小聪明的反差人设；第1-3章笑点与投资返还爽感并行，末尾留住宗门大秘。",
        "pitfalls": "轻喜剧不等于无脑玩梗；修炼体系、人物情感弧光与债主势力扩张必须扎扎实实，否则长线追订崩盘。",
        "sample_idea": "主角穿成修真界人人避之不及的「破产洞府债主」，靠给各路天才做灵根分期贷赚取十倍修为返还，一路把正道天骄全变成自己的合伙人。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "起点男频",
        "category": "高武玄幻",
        "golden_finger": "万物破绽推演（拆解武学直破宗师）",
        "genre": "硬核逻辑 · 高武玄幻",
        "title": "万物破绽推演（拆解武学直破宗师） + 硬核逻辑 · 高武玄幻",
        "tags": "硬核高武,武道热血,严谨战力,十二天王风向",
        "heat_score": 94,
        "hook_formula": "开篇即有清晰的武道阶层压迫，主角以万物破绽推演拆解招式/药理/制度破局；第3章打出拳拳到肉的第一场以弱胜强正面战。",
        "pitfalls": "战力切忌通货膨胀；每次破境都要有可感知的力量质感、环境细节与江湖格局连锁反应。",
        "sample_idea": "前刑侦律师穿进旧武门阀林立的乱世，凭破绽推演与力学质证拆解天下宗师绝学，把每一场死斗都打成无懈可击的「公开处刑」。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "起点男频",
        "category": "奇幻秘术",
        "golden_finger": "拍摄死者最后三分钟残影的铜版相机",
        "genre": "蒸汽朋克 · 克苏鲁秘术",
        "title": "拍摄死者最后三分钟残影的铜版相机 + 蒸汽朋克 · 克苏鲁秘术",
        "tags": "蒸汽朋克,克苏鲁,秘术序列,理性解谜",
        "heat_score": 92,
        "hook_formula": "雾气、煤气灯、机械齿轮与不可名状异象同框；主角凭铜版相机与理性推演破获首次超凡谋杀，并拿到一条禁忌序列晋升线索。",
        "pitfalls": "切忌前5章抛出一堆生僻译名与世界观说明文；先用一桩离奇小案把读者拉进冷冽质感里。",
        "sample_idea": "雾都专利局的小职员负责审查危险发明，却收到一份能记录「死者最后三分钟视觉残影」的铜版相机图纸，由此卷入地下教团与齿轮议会的战争。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "起点男频",
        "category": "永夜末日",
        "golden_finger": "吞噬旧日遗物升级的薪火炉心安全屋",
        "genre": "永夜废土 · 庇护所生存",
        "title": "吞噬旧日遗物升级的薪火炉心安全屋 + 永夜废土 · 庇护所生存",
        "tags": "永夜末日,庇护所流,漫剧爆款,生存经营",
        "heat_score": 93,
        "hook_formula": "永夜降临、火源渐熄的强压迫画面开场；第1章点亮可吞噬升级的安全屋，第3章展示资源交易与外部流民/掠夺者阵营的锋利博弈。",
        "pitfalls": "不要只写闷头种田；每升一级庇护所，都要引来更诡异的夜魔机制与更复杂的人性合作/背叛。",
        "sample_idea": "太阳熄灭后的第十年，主角在废弃灯塔里唤醒了「薪火炉心」，能靠吞噬旧时代遗物升级防御与光照范围，成为黑暗航道上最危险的守夜人。",
        "source": "curated",
        "published_at": "2026-12",
    },
    {
        "platform": "起点男频",
        "category": "都市垂类",
        "golden_finger": "预知72小时大宗商品与航运异动",
        "genre": "海外都市 · 异国淘金商战",
        "title": "预知72小时大宗商品与航运异动 + 海外都市 · 异国淘金商战",
        "tags": "海外都市,专业垂类,异国淘金,十二天王风向",
        "heat_score": 90,
        "hook_formula": "选一个新鲜具体的异国切口（东欧能源、北美律所/农场、南美矿业等），用真实行业细节与先手信息差制造新鲜感，前3章落地第一笔暴利交易。",
        "pitfalls": "杜绝悬浮装逼与刻板脸谱；行业术语点到为止，让外行也能一秒看懂利益得失与胜负筹码。",
        "sample_idea": "大厂供应链经理意外魂穿九十年代末东欧港口小镇，靠预知72小时期货与货运异动，在混乱的私营化浪潮中接管了整条冷链铁路。",
        "source": "curated",
        "published_at": "2026-12",
    },
]

LIVE_RSS_QUERIES: list[tuple[str, str]] = [
    ("番茄男频", "番茄小说 爆款 题材"),
    ("番茄男频", "番茄小说 巅峰榜 爆款"),
    ("起点男频", "起点 十二天王 爆款 题材"),
    ("起点男频", "网文 爆款 题材 男频"),
]

FEMALE_RSS_QUERIES: list[tuple[str, str]] = [
    ("番茄女频", "番茄小说 女频 爆款 题材"),
    ("番茄女频", "番茄女频 现言脑洞 穿书 热门"),
]

GENERAL_RSS_QUERIES: list[tuple[str, str]] = [
    ("综合", "2026 网文 爆款 题材 黑马"),
    ("综合", "短剧 AI漫剧 改编 小说 热门"),
]

_TAG_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("短剧", "短剧改编"),
    ("漫剧", "AI漫剧"),
    ("修仙", "修仙"),
    ("仙侠", "仙侠"),
    ("高武", "高武"),
    ("玄幻", "玄幻"),
    ("规则怪谈", "规则怪谈"),
    ("悬疑", "悬疑"),
    ("末世", "末世"),
    ("庇护所", "庇护所"),
    ("十二天王", "十二天王"),
    ("蒸汽朋克", "蒸汽朋克"),
    ("克苏鲁", "克苏鲁"),
    ("都市", "都市"),
    ("重生", "重生"),
    ("权谋", "权谋"),
    ("脑洞", "脑洞"),
)


def seed_curated_trends(conn: sqlite3.Connection) -> int:
    """Idempotently seed curated 2026 tracks and upgrade legacy rows lacking golden_finger."""
    from .db import upsert_trend

    count = int(conn.execute("SELECT COUNT(*) FROM trend_topics WHERE source = 'curated'").fetchone()[0])
    if count == 0:
        for item in CURATED_TRENDS:
            upsert_trend(conn, item, commit=False)
        return len(CURATED_TRENDS)

    # Upgrade legacy curated rows created before golden_finger/genre columns existed.
    upgraded = 0
    for item in CURATED_TRENDS:
        row = conn.execute(
            "SELECT id, golden_finger FROM trend_topics WHERE source = 'curated' AND platform = ? AND category = ?",
            (item["platform"], item["category"]),
        ).fetchone()
        if row is not None and not str(row["golden_finger"] or "").strip():
            conn.execute(
                """
                UPDATE trend_topics
                SET title = ?, golden_finger = ?, genre = ?, tags = ?, heat_score = ?,
                    hook_formula = ?, pitfalls = ?, sample_idea = ?
                WHERE id = ?
                """,
                (
                    item["title"],
                    item["golden_finger"],
                    item["genre"],
                    item["tags"],
                    int(item["heat_score"]),
                    item["hook_formula"],
                    item["pitfalls"],
                    item["sample_idea"],
                    row["id"],
                ),
            )
            upgraded += 1
    return upgraded


def _strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _format_pub_date(raw: str) -> tuple[str, int]:
    """Return (YYYY-MM-DD, recency_heat_score)."""
    if not raw:
        return "", 76
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        days_old = max(0, (datetime.now(timezone.utc) - dt).days)
        if days_old <= 14:
            heat = 93
        elif days_old <= 60:
            heat = 87
        elif days_old <= 180:
            heat = 80
        elif days_old <= 365:
            heat = 74
        else:
            heat = 68
        return dt.strftime("%Y-%m-%d"), heat
    except (TypeError, ValueError):
        return raw[:10], 75


def _infer_tags(text: str, platform: str) -> str:
    found = [tag for kw, tag in _TAG_KEYWORDS if kw in text]
    if not found:
        found = ["男频风向", "热门IP" if "IP" in text or "改编" in text else "新趋势"]
    if platform not in found:
        found.insert(0, platform.replace("男频", ""))
    return ",".join(found[:5])


def _build_custom_queries(
    custom_query: str,
    platforms: list[str] | None,
    batch_index: int,
) -> list[tuple[str, str]]:
    q = custom_query.strip()
    if "女频" in q:
        platform_label = "番茄女频" if "番茄" in q else "综合"
    elif "番茄" in q:
        platform_label = "番茄男频"
    elif "起点" in q:
        platform_label = "起点男频"
    elif platforms and len([p for p in platforms if p and p.strip()]) == 1:
        platform_label = [p.strip() for p in platforms if p and p.strip()][0]
    else:
        platform_label = "综合"

    domain_markers = ("网文", "小说", "番茄", "起点", "男频", "女频")
    if any(m in q for m in domain_markers):
        if batch_index == 0:
            final_q = q
        else:
            extra = ("热门 题材", "新书 脑洞", "高分 创新", "爆款 玩法")[int(batch_index) % 4]
            final_q = f"{q} {extra}"
    else:
        suffixes = (
            "2026 网文 爆款 题材 玩法",
            "网文 脑洞 创新 组合",
            "番茄 起点 热门 新书",
            "小说 高分 变体 推荐",
        )
        final_q = f"{q} {suffixes[int(batch_index) % len(suffixes)]}"
    return [(platform_label, final_q)]


def _select_platform_queries(
    platforms: list[str] | None,
    *,
    male_queries: list[tuple[str, str]],
    female_queries: list[tuple[str, str]],
    general_queries: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    wanted = {p.strip() for p in (platforms or []) if p and p.strip()}
    if not wanted or "全部" in wanted:
        return list(male_queries)
    selected: list[tuple[str, str]] = []
    for pair in male_queries:
        if pair[0] in wanted:
            selected.append(pair)
    if "番茄女频" in wanted:
        selected.extend(female_queries)
    if "综合" in wanted:
        selected.extend(general_queries)
    return selected or list(male_queries)


def fetch_live_trend_signals(
    platforms: list[str] | None = None,
    *,
    custom_query: str = "",
    batch_index: int = 0,
    timeout_s: float = 10.0,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch clean, open Bing News RSS trend signals (zero scraping / zero CAPTCHA bypass)."""
    if (custom_query or "").strip():
        queries = _build_custom_queries(custom_query, platforms, batch_index)
    else:
        queries = _select_platform_queries(
            platforms,
            male_queries=LIVE_RSS_QUERIES,
            female_queries=FEMALE_RSS_QUERIES,
            general_queries=GENERAL_RSS_QUERIES,
        )

    owns = client is None
    http = client or httpx.Client(
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        timeout=timeout_s,
        follow_redirects=True,
    )
    signals: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_titles: set[str] = set()

    try:
        for platform, q in queries:
            url = f"https://www.bing.com/news/search?q={quote(q)}&format=rss&setlang=zh-hans"
            try:
                resp = http.get(url, timeout=timeout_s)
                if resp.status_code >= 400:
                    errors.append(f"{q}: HTTP {resp.status_code}")
                    continue
                root = ET.fromstring(resp.text)
                for item in root.findall(".//item")[:6]:
                    title = _strip_html(item.findtext("title") or "")
                    norm = re.sub(r"\s+", "", title).lower()
                    if not title or norm in seen_titles:
                        continue
                    seen_titles.add(norm)
                    desc = _strip_html(item.findtext("description") or "")
                    link = (item.findtext("link") or "").strip()
                    pub_date, heat = _format_pub_date((item.findtext("pubDate") or "").strip())
                    blob = f"{title} {desc}"
                    signals.append(
                        {
                            "platform": platform,
                            "category": "行业风向",
                            "title": title[:90],
                            "tags": _infer_tags(blob, platform),
                            "heat_score": heat,
                            "hook_formula": desc[:200],
                            "pitfalls": "",
                            "sample_idea": "",
                            "source": "live_rss",
                            "source_url": link,
                            "published_at": pub_date,
                        }
                    )
            except Exception as exc:
                errors.append(f"{q}: {exc}")
    finally:
        if owns:
            http.close()

    signals.sort(key=lambda s: (s.get("published_at") or "", int(s.get("heat_score") or 0)), reverse=True)
    return {"signals": signals, "fetched_count": len(signals), "errors": errors}


SEARCH_TREND_QUERY_BATCHES: list[list[tuple[str, str]]] = [
    [
        ("番茄男频", "番茄小说 2026 男频 爆款 题材 规则怪谈 都市脑洞"),
        ("起点男频", "起点中文网 2026 十二天王 月票榜 热门男频 题材"),
    ],
    [
        ("番茄男频", "番茄小说 2026 末世 科幻 历史脑洞 高分 爆款"),
        ("起点男频", "起点男频 2026 悬疑 仙侠 轻小说 黑马 新书榜"),
    ],
    [
        ("番茄男频", "番茄小说 2026 短剧改编 都市异能 反套路 热门男频"),
        ("起点男频", "起点中文网 2026 历史架空 奇幻 诸天无限 畅销榜"),
    ],
    [
        ("番茄男频", "番茄男频 2026 悬疑灵异 游戏现实 诡异 爆款题材"),
        ("起点男频", "起点 2026 科幻 末日废土 都市职场 热门新书"),
    ],
]

FEMALE_SEARCH_TREND_QUERY_BATCHES: list[list[tuple[str, str]]] = [
    [
        ("番茄女频", "番茄小说 2026 女频 爆款 现言脑洞 穿书 题材"),
        ("番茄女频", "番茄女频 2026 巅峰榜 古代言情 甜宠 逆袭 热门"),
    ],
    [
        ("番茄女频", "番茄小说 2026 女频 年代文 种田 经营 爽文 爆款"),
        ("番茄女频", "番茄女频 2026 快穿 系统 无限流 女强 热门题材"),
    ],
    [
        ("番茄女频", "番茄小说 2026 女频 悬疑 推理 民俗 怪谈 爆款"),
        ("番茄女频", "番茄女频 2026 宫斗 宅斗 重生 大女主 高分新书"),
    ],
    [
        ("番茄女频", "番茄小说 2026 女频 豪门 读心术 反套路 热门榜单"),
        ("番茄女频", "番茄女频 2026 仙侠 幻想言情 囤货 末世 爆款"),
    ],
]

GENERAL_SEARCH_TREND_QUERY_BATCHES: list[list[tuple[str, str]]] = [
    [
        ("综合", "2026 网文 黑马 爆款 题材 番茄 起点 趋势"),
        ("综合", "2026 AI漫剧 短剧改编 小说 热门题材"),
    ],
    [
        ("综合", "2026 网络文学 悬疑 脑洞 群像 热门新书 盘点"),
        ("综合", "2026 网文 科幻 末世 规则怪谈 玩法 趋势"),
    ],
    [
        ("综合", "2026 网文 历史 架空 种田 经营 爆款 榜单"),
        ("综合", "2026 小说 创新 金手指 设定 反套路 热门"),
    ],
    [
        ("综合", "2026 网文 跨界 职场 民俗 奇幻 黑马 盘点"),
        ("综合", "2026 番茄 起点 爆款 题材 排行榜 总结"),
    ],
]

SEARCH_TREND_QUERIES: list[tuple[str, str]] = SEARCH_TREND_QUERY_BATCHES[0]


def fetch_trends_with_search(
    conn: sqlite3.Connection,
    *,
    platforms: list[str] | None = None,
    custom_query: str = "",
    batch_index: int = 0,
    exclude_titles: list[str] | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch live trend signals using the configured Web Search provider (with RSS fallback)."""
    from .db import resolve_search_credentials
    from .websearch import SEARCH_PROVIDER_PRESETS, run_web_search

    settings, api_key, _key_source = resolve_search_credentials(conn)
    provider = str(settings.get("provider") or "minimax").lower()
    preset = SEARCH_PROVIDER_PRESETS.get(provider, {})
    cleaned_custom = (custom_query or "").strip()
    excluded_norm = {
        re.sub(r"\s+", "", str(t or "")).lower()
        for t in (exclude_titles or [])
        if str(t or "").strip()
    }

    if not settings.get("enabled") or provider == "bing_rss" or (preset.get("needs_key") and not api_key):
        fallback = fetch_live_trend_signals(
            platforms=platforms,
            custom_query=cleaned_custom,
            batch_index=batch_index,
            client=client,
        )
        sigs = list(fallback.get("signals") or [])
        if excluded_norm and sigs:
            fresh_first = [s for s in sigs if re.sub(r"\s+", "", s.get("title") or "").lower() not in excluded_norm]
            if fresh_first:
                sigs = fresh_first + [s for s in sigs if re.sub(r"\s+", "", s.get("title") or "").lower() in excluded_norm]
            fallback = {**fallback, "signals": sigs}
        note = ""
        if provider != "bing_rss" and preset.get("needs_key") and not api_key:
            note = f"{preset.get('label', provider)} 未配置 API Key，已回退到 Bing RSS"
        return {**fallback, "provider": "bing_rss", "note": note}

    if cleaned_custom:
        queries = _build_custom_queries(cleaned_custom, platforms, batch_index)
    else:
        idx = int(batch_index)
        queries = _select_platform_queries(
            platforms,
            male_queries=SEARCH_TREND_QUERY_BATCHES[idx % len(SEARCH_TREND_QUERY_BATCHES)],
            female_queries=FEMALE_SEARCH_TREND_QUERY_BATCHES[idx % len(FEMALE_SEARCH_TREND_QUERY_BATCHES)],
            general_queries=GENERAL_SEARCH_TREND_QUERY_BATCHES[idx % len(GENERAL_SEARCH_TREND_QUERY_BATCHES)],
        )

    signals: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_titles: set[str] = set()

    def _run_one(pair: tuple[str, str]) -> tuple[str, str, list[dict[str, Any]], str | None]:
        plat, query = pair
        try:
            items = run_web_search(
                settings,
                api_key,
                query,
                max_results=int(settings.get("max_results") or 6),
                client=client,
            )
            return plat, query, items, None
        except Exception as exc:
            return plat, query, [], str(exc)

    if len(queries) > 1 and client is None:
        with ThreadPoolExecutor(max_workers=min(3, len(queries))) as pool:
            batch_results = list(pool.map(_run_one, queries))
    else:
        batch_results = [_run_one(pair) for pair in queries]

    for platform, q, items, err in batch_results:
        if err is not None:
            errors.append(f"{q}: {err}")
            continue
        for it in items:
            title = str(it.get("title") or "").strip()
            norm = re.sub(r"\s+", "", title).lower()
            if not title or norm in seen_titles:
                continue
            seen_titles.add(norm)
            snippet = str(it.get("snippet") or "").strip()
            pub_date = str(it.get("published_at") or "").strip()
            blob = f"{title} {snippet}"
            signals.append(
                {
                    "platform": platform,
                    "category": "联网风向",
                    "title": title[:90],
                    "tags": _infer_tags(blob, platform),
                    "heat_score": 92 if pub_date.startswith("2026") else 84,
                    "hook_formula": snippet[:220],
                    "pitfalls": "",
                    "sample_idea": "",
                    "source": "live_rss",
                    "source_url": str(it.get("url") or "").strip(),
                    "published_at": pub_date,
                }
            )

    if excluded_norm and signals:
        fresh_first = [s for s in signals if re.sub(r"\s+", "", s.get("title") or "").lower() not in excluded_norm]
        if fresh_first:
            signals = fresh_first + [s for s in signals if re.sub(r"\s+", "", s.get("title") or "").lower() in excluded_norm]

    return {"provider": provider, "signals": signals, "fetched_count": len(signals), "errors": errors, "note": ""}


def save_raw_rss_signals(
    conn: sqlite3.Connection,
    signals: list[dict[str, Any]],
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Zero-LLM saver for freshly fetched public RSS trend signals."""
    from .db import upsert_trend

    saved: list[dict[str, Any]] = []
    for sig in signals[:limit]:
        saved.append(upsert_trend(conn, {**sig, "source": "live_rss"}, commit=False))
    conn.commit()
    return saved
