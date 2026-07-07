import argparse
import html
import json
import logging
import os
import re
import smtplib
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from dateutil import tz as date_tz
from dotenv import load_dotenv


DEFAULT_TIMEOUT = 15
DEFAULT_LOOKBACK_HOURS = 36
DEFAULT_MAX_ITEMS = 12
USER_AGENT = (
    "AI-Daily-Brief/1.0 (+https://github.com/your-name/ai-daily-brief; "
    "contact: configured-by-user)"
)

FOCUS_KEYWORDS = {
    "codex": 12,
    "agent": 10,
    "agents": 10,
    "workflow": 9,
    "automation": 9,
    "automate": 9,
    "ai design": 12,
    "design": 7,
    "figma": 10,
    "photoshop": 10,
    "firefly": 10,
    "image generation": 11,
    "text-to-image": 10,
    "flux": 10,
    "midjourney": 10,
    "stable diffusion": 10,
    "comfyui": 12,
    "video generation": 11,
    "runway": 10,
    "kling": 10,
    "pika": 10,
    "ecommerce": 12,
    "e-commerce": 12,
    "shopify": 12,
    "product photography": 12,
    "website builder": 9,
    "llm": 7,
    "rag": 7,
    "multimodal": 8,
    "open source": 8,
    "release": 8,
    "api": 7,
    "model": 8,
    "模型": 9,
    "发布": 8,
    "图像": 10,
    "生图": 12,
    "视频": 10,
    "设计": 10,
    "电商": 12,
    "自动化": 12,
    "工作流": 11,
    "智能体": 10,
    "独立站": 10,
    "网站": 7,
}

LOW_VALUE_KEYWORDS = [
    "sponsored",
    "advertisement",
    "coupon",
    "deal",
    "black friday",
    "webinar registration",
    "press release",
    "推广",
    "广告",
    "优惠券",
    "软文",
]

SECTION_RULES = [
    (
        "模型 / 产品更新",
        ["model", "api", "release", "launch", "openai", "anthropic", "gemini", "claude", "模型", "发布", "产品"],
    ),
    (
        "AI 设计与内容生产",
        [
            "design",
            "image",
            "video",
            "figma",
            "photoshop",
            "firefly",
            "midjourney",
            "runway",
            "kling",
            "pika",
            "comfyui",
            "设计",
            "图像",
            "生图",
            "视频",
        ],
    ),
    (
        "Agent / 自动化 / Codex / 工作流",
        ["agent", "workflow", "automation", "codex", "rag", "智能体", "自动化", "工作流"],
    ),
    (
        "开源工具 / GitHub 项目",
        ["github", "open source", "opensource", "repo", "release", "framework", "开源", "项目"],
    ),
]


class SecretFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]):
        super().__init__()
        self._secrets = [s for s in secrets if s and len(s) >= 6]

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        for secret in self._secrets:
            if secret in message:
                message = message.replace(secret, "***REDACTED***")
        record.msg = message
        record.args = ()
        return True


@dataclass
class Source:
    name: str
    type: str
    url: str
    category: str
    enabled: bool = True
    priority: int = 5
    language: str = "en"
    tags: List[str] = field(default_factory=list)


@dataclass
class BriefItem:
    title: str
    url: str
    source_name: str
    source_type: str
    category: str
    published_at: datetime
    description: str = ""
    tags: List[str] = field(default_factory=list)
    language: str = "en"
    date_is_estimated: bool = False
    relevance_score: float = 0
    source_quality_score: float = 0
    freshness_score: float = 0
    practical_value_score: float = 0
    final_score: float = 0
    chinese_summary: str = ""
    why_important: str = ""
    section: str = "模型 / 产品更新"


@dataclass
class RunStats:
    started_at: datetime
    total_sources: int = 0
    success_sources: int = 0
    failed_sources: int = 0
    fetched_items: int = 0
    selected_items: int = 0
    failures: List[str] = field(default_factory=list)


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    secrets = [
        os.getenv("SMTP_PASSWORD", ""),
        os.getenv("LLM_API_KEY", ""),
        os.getenv("SMTP_USER", ""),
    ]
    secret_filter = SecretFilter(secrets)
    for handler in logging.getLogger().handlers:
        handler.addFilter(secret_filter)


def load_sources(path: str) -> List[Source]:
    with open(path, "r", encoding="utf-8") as file:
        raw = yaml.safe_load(file) or {}
    sources = []
    for item in raw.get("sources", []):
        sources.append(
            Source(
                name=item["name"],
                type=item["type"],
                url=item["url"],
                category=item.get("category", "uncategorized"),
                enabled=bool(item.get("enabled", True)),
                priority=int(item.get("priority", 5)),
                language=item.get("language", "en"),
                tags=list(item.get("tags", [])),
            )
        )
    return sources


def parse_datetime(value: Any, now: datetime) -> Tuple[datetime, bool]:
    if not value:
        return now, True
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, time.struct_time):
        parsed = datetime(*value[:6], tzinfo=timezone.utc)
    else:
        try:
            parsed = date_parser.parse(str(value))
        except (ValueError, TypeError, OverflowError):
            return now, True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc), False


def normalize_url(url: str) -> str:
    parsed = urlparse(url)
    query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}
    ]
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            "",
            urlencode(query),
            "",
        )
    )


def clean_text(value: str, limit: int = 600) -> str:
    text = BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def is_recent(item: BriefItem, cutoff: datetime) -> bool:
    if item.date_is_estimated:
        return True
    return item.published_at >= cutoff


def fetch_rss_source(source: Source, now: datetime) -> List[BriefItem]:
    response = requests.get(
        source.url,
        headers={"User-Agent": USER_AGENT},
        timeout=DEFAULT_TIMEOUT,
    )
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    items = []
    for entry in feed.entries[:40]:
        title = clean_text(entry.get("title", ""), 220)
        link = entry.get("link", "")
        if not title or not link:
            continue
        published_raw = (
            entry.get("published_parsed")
            or entry.get("updated_parsed")
            or entry.get("published")
            or entry.get("updated")
        )
        published_at, estimated = parse_datetime(published_raw, now)
        description = clean_text(entry.get("summary", "") or entry.get("description", ""))
        items.append(
            BriefItem(
                title=title,
                url=link,
                source_name=source.name,
                source_type=source.type,
                category=source.category,
                published_at=published_at,
                description=description,
                tags=source.tags,
                language=source.language,
                date_is_estimated=estimated,
            )
        )
    return items


def fetch_arxiv_source(source: Source, now: datetime) -> List[BriefItem]:
    return fetch_rss_source(source, now)


def github_api_url(url: str) -> Optional[str]:
    parsed = urlparse(url)
    if parsed.netloc.lower() != "github.com":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) >= 2 and "releases" in parts:
        owner, repo = parts[0], parts[1]
        return f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=20"
    return None


def fetch_github_source(source: Source, now: datetime) -> List[BriefItem]:
    api_url = github_api_url(source.url)
    if api_url:
        response = requests.get(
            api_url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
            timeout=DEFAULT_TIMEOUT,
        )
        response.raise_for_status()
        releases = response.json()
        items = []
        for release in releases[:20]:
            published_at, estimated = parse_datetime(
                release.get("published_at") or release.get("created_at"), now
            )
            title = clean_text(release.get("name") or release.get("tag_name") or "", 220)
            html_url = release.get("html_url")
            if not title or not html_url:
                continue
            items.append(
                BriefItem(
                    title=title,
                    url=html_url,
                    source_name=source.name,
                    source_type=source.type,
                    category=source.category,
                    published_at=published_at,
                    description=clean_text(release.get("body", "")),
                    tags=source.tags,
                    language=source.language,
                    date_is_estimated=estimated,
                )
            )
        return items
    return fetch_web_source(source, now)


def extract_meta_datetime(soup: BeautifulSoup, now: datetime) -> Tuple[datetime, bool]:
    selectors = [
        ("meta", {"property": "article:published_time"}),
        ("meta", {"name": "pubdate"}),
        ("meta", {"name": "publishdate"}),
        ("meta", {"name": "date"}),
        ("time", {}),
    ]
    for tag_name, attrs in selectors:
        tag = soup.find(tag_name, attrs=attrs)
        if not tag:
            continue
        value = tag.get("content") or tag.get("datetime") or tag.get_text(" ", strip=True)
        parsed, estimated = parse_datetime(value, now)
        if not estimated:
            return parsed, False
    return now, True


def fetch_web_source(source: Source, now: datetime) -> List[BriefItem]:
    response = requests.get(
        source.url,
        headers={"User-Agent": USER_AGENT},
        timeout=DEFAULT_TIMEOUT,
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    page_description = ""
    meta_description = soup.find("meta", attrs={"name": "description"})
    if meta_description:
        page_description = clean_text(meta_description.get("content", ""))
    published_at, estimated = extract_meta_datetime(soup, now)

    candidates: List[Tuple[str, str, str]] = []
    for tag in soup.select("article a[href], h1 a[href], h2 a[href], h3 a[href], a[href]"):
        title = clean_text(tag.get_text(" ", strip=True), 220)
        href = tag.get("href", "")
        if len(title) < 12 or not href:
            continue
        url = urljoin(source.url, href)
        parsed = urlparse(url)
        if not parsed.scheme.startswith("http"):
            continue
        candidates.append((title, url, page_description))

    seen = set()
    items = []
    for title, url, description in candidates[:35]:
        key = normalize_url(url)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            BriefItem(
                title=title,
                url=url,
                source_name=source.name,
                source_type=source.type,
                category=source.category,
                published_at=published_at,
                description=description,
                tags=source.tags,
                language=source.language,
                date_is_estimated=estimated,
            )
        )
    return items


def fetch_source(source: Source, now: datetime) -> List[BriefItem]:
    if source.type in {"rss", "atom"}:
        return fetch_rss_source(source, now)
    if source.type == "arxiv":
        return fetch_arxiv_source(source, now)
    if source.type == "github":
        return fetch_github_source(source, now)
    if source.type == "web":
        return fetch_web_source(source, now)
    logging.warning("Unsupported source type for %s: %s", source.name, source.type)
    return []


def fetch_all_items(sources: List[Source], lookback_hours: int, stats: RunStats) -> List[BriefItem]:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)
    enabled_sources = [source for source in sources if source.enabled]
    stats.total_sources = len(enabled_sources)
    all_items: List[BriefItem] = []
    for source in sorted(enabled_sources, key=lambda item: item.priority, reverse=True):
        try:
            items = fetch_source(source, now)
            recent_items = [item for item in items if is_recent(item, cutoff)]
            all_items.extend(recent_items)
            stats.success_sources += 1
            logging.info(
                "Fetched %s items from %s, kept %s recent items",
                len(items),
                source.name,
                len(recent_items),
            )
        except Exception as exc:
            stats.failed_sources += 1
            stats.failures.append(source.name)
            logging.warning("Failed to fetch source %s: %s", source.name, exc)
    stats.fetched_items = len(all_items)
    return all_items


def keyword_score(text: str) -> float:
    text_lower = text.lower()
    score = 0.0
    for keyword, weight in FOCUS_KEYWORDS.items():
        if keyword.lower() in text_lower:
            score += weight
    return min(score, 100)


def is_low_value(item: BriefItem) -> bool:
    text = f"{item.title} {item.description}".lower()
    return any(keyword in text for keyword in LOW_VALUE_KEYWORDS)


def score_item(item: BriefItem, now: datetime, source_priority: int) -> BriefItem:
    text = f"{item.title} {item.description} {' '.join(item.tags)} {item.category}"
    item.relevance_score = min(100, 35 + keyword_score(text))

    category_bonus = 0
    if item.category in {"official", "research", "open_source"}:
        category_bonus = 18
    elif item.category in {"design_ecommerce_video", "media"}:
        category_bonus = 10
    type_bonus = 10 if item.source_type in {"rss", "arxiv", "github"} else 4
    item.source_quality_score = min(100, 45 + source_priority * 4 + category_bonus + type_bonus)

    age_hours = max(0.0, (now - item.published_at).total_seconds() / 3600)
    if item.date_is_estimated:
        item.freshness_score = 62
    elif age_hours <= 12:
        item.freshness_score = 100
    elif age_hours <= 24:
        item.freshness_score = 88
    elif age_hours <= 36:
        item.freshness_score = 74
    else:
        item.freshness_score = 45

    practical_terms = [
        "api",
        "release",
        "launched",
        "available",
        "github",
        "tool",
        "workflow",
        "template",
        "demo",
        "plugin",
        "extension",
        "design",
        "ecommerce",
        "shopify",
        "video",
        "image",
        "自动化",
        "工具",
        "上线",
        "发布",
        "设计",
        "电商",
        "视频",
        "图像",
    ]
    practical_hits = sum(1 for term in practical_terms if term.lower() in text.lower())
    item.practical_value_score = min(100, 42 + practical_hits * 8)

    penalty = 0
    if len(clean_text(item.description)) < 40:
        penalty += 8
    if is_low_value(item):
        penalty += 25
    if item.title.endswith("?") or "shocking" in item.title.lower():
        penalty += 8

    item.final_score = round(
        item.relevance_score * 0.35
        + item.source_quality_score * 0.25
        + item.freshness_score * 0.20
        + item.practical_value_score * 0.20
        - penalty,
        2,
    )
    item.section = choose_section(item)
    return item


def choose_section(item: BriefItem) -> str:
    text = f"{item.title} {item.description} {' '.join(item.tags)} {item.category}".lower()
    best_section = "模型 / 产品更新"
    best_hits = -1
    for section, keywords in SECTION_RULES:
        hits = sum(1 for keyword in keywords if keyword.lower() in text)
        if hits > best_hits:
            best_section = section
            best_hits = hits
    return best_section


def title_similarity(a: str, b: str) -> float:
    from difflib import SequenceMatcher

    clean_a = re.sub(r"[^\w\u4e00-\u9fff]+", " ", a.lower()).strip()
    clean_b = re.sub(r"[^\w\u4e00-\u9fff]+", " ", b.lower()).strip()
    return SequenceMatcher(None, clean_a, clean_b).ratio()


def deduplicate_items(items: List[BriefItem]) -> List[BriefItem]:
    by_url: Dict[str, BriefItem] = {}
    for item in items:
        key = normalize_url(item.url)
        current = by_url.get(key)
        if not current or item.final_score > current.final_score:
            by_url[key] = item

    unique = sorted(by_url.values(), key=lambda item: item.final_score, reverse=True)
    result: List[BriefItem] = []
    for item in unique:
        duplicate_index = None
        for index, kept in enumerate(result):
            if title_similarity(item.title, kept.title) >= 0.88:
                duplicate_index = index
                break
        if duplicate_index is None:
            result.append(item)
        elif item.final_score > result[duplicate_index].final_score:
            result[duplicate_index] = item
    return result


def select_items(items: List[BriefItem], sources: List[Source], max_items: int) -> List[BriefItem]:
    now = datetime.now(timezone.utc)
    priority_map = {source.name: source.priority for source in sources}
    scored = [
        score_item(item, now, priority_map.get(item.source_name, 5))
        for item in items
        if item.title and item.url and not is_low_value(item)
    ]
    unique = deduplicate_items(scored)
    selected = sorted(unique, key=lambda item: item.final_score, reverse=True)[:max(8, min(max_items, 12))]
    return selected


def fallback_summary(item: BriefItem) -> Tuple[str, str]:
    description = clean_text(item.description, 160)
    if description:
        summary = f"{item.title}。{description}"
    else:
        summary = f"{item.title}。这条内容来自 {item.source_name}，可作为今日 AI 动态的快速线索。"
    summary = clean_text(summary, 120)
    why = "它和你的 AI 设计、电商视觉、内容生产或自动化工作流关注方向存在交集，值得快速浏览原文判断是否可落地。"
    return summary, why


def call_llm_for_summaries(items: List[BriefItem]) -> Optional[Dict[int, Dict[str, str]]]:
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        logging.info("LLM_API_KEY is not configured; using fallback summary mode.")
        return None

    base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4.1-mini")
    endpoint = f"{base_url}/chat/completions"
    payload_items = [
        {
            "index": index,
            "title": item.title,
            "source": item.source_name,
            "category": item.category,
            "tags": item.tags,
            "description": clean_text(item.description, 500),
            "url": item.url,
        }
        for index, item in enumerate(items)
    ]
    prompt = (
        "你是面向设计师、电商视觉、AI 生图、AI 视频、自动化工作流、个人网站和 Codex 编程提效的中文 AI 日报编辑。"
        "请为每条内容生成中文摘要和为什么重要。摘要 80-120 字，表达自然，不要翻译腔，不堆术语。"
        "如果内容有落地价值，请明确说明可用于哪里。只返回 JSON 数组，每项包含 index, summary, why_important。"
    )
    try:
        response = requests.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(payload_items, ensure_ascii=False)},
                ],
                "temperature": 0.3,
            },
            timeout=45,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        content = content.strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.MULTILINE).strip()
        parsed = json.loads(content)
        return {int(entry["index"]): entry for entry in parsed}
    except Exception as exc:
        logging.warning("LLM summary failed; using fallback summary mode: %s", exc)
        return None


def enrich_summaries(items: List[BriefItem]) -> None:
    llm_result = call_llm_for_summaries(items)
    for index, item in enumerate(items):
        if llm_result and index in llm_result:
            entry = llm_result[index]
            item.chinese_summary = clean_text(entry.get("summary", ""), 180)
            item.why_important = clean_text(entry.get("why_important", ""), 180)
        if not item.chinese_summary or not item.why_important:
            item.chinese_summary, item.why_important = fallback_summary(item)


def generate_suggestions(items: List[BriefItem]) -> List[str]:
    text = " ".join(f"{item.title} {' '.join(item.tags)} {item.category}" for item in items).lower()
    suggestions = []
    if any(keyword in text for keyword in ["image", "video", "figma", "photoshop", "comfyui", "runway", "设计", "图像", "视频"]):
        suggestions.append("挑 1 个和生图、视频或设计工具相关的更新，做一个 30 分钟小样，记录能否用于商品图、封面或网站视觉。")
    if any(keyword in text for keyword in ["agent", "workflow", "codex", "automation", "自动化", "工作流"]):
        suggestions.append("把今天出现的 Agent / 自动化工具按“能否减少重复操作”打分，优先尝试能接入现有 Codex 或脚本流程的方案。")
    if any(keyword in text for keyword in ["shopify", "ecommerce", "website", "product photography", "电商", "独立站", "网站"]):
        suggestions.append("从电商、独立站或产品摄影相关内容里选 1 条，转化成一个页面、商品图或内容生产流程的可执行清单。")

    defaults = [
        "把今日最重要 5 条中的官方模型或 API 更新加入观察清单，关注它是否能降低内容生产成本。",
        "为个人网站或作品集预留一个“AI 实验记录”栏目，积累可复用的提示词、流程和前后对比。",
        "将开源工具更新分成“立即可试”“稍后观察”“暂不需要”三类，避免被信息流牵着走。",
    ]
    for item in defaults:
        if len(suggestions) >= 3:
            break
        suggestions.append(item)
    return suggestions[:3]


def format_date(dt: datetime, tz: Any) -> str:
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def render_item_card(item: BriefItem, tz: Any, rank: Optional[int] = None) -> str:
    title = html.escape(item.title)
    source = html.escape(item.source_name)
    summary = html.escape(item.chinese_summary)
    why = html.escape(item.why_important)
    date = html.escape(format_date(item.published_at, tz))
    rank_html = f"<span style='color:#8a6d1f;font-weight:700;'>#{rank}</span> " if rank else ""
    return f"""
    <div style="border:1px solid #e7e2d8;border-radius:8px;padding:16px;margin:12px 0;background:#ffffff;">
      <div style="font-size:17px;line-height:1.45;font-weight:700;color:#161616;">{rank_html}{title}</div>
      <div style="font-size:12px;color:#777;margin-top:6px;">{source} · {date} · score {item.final_score:.1f}</div>
      <p style="font-size:14px;line-height:1.7;color:#2f2f2f;margin:12px 0 8px;"><strong>摘要：</strong>{summary}</p>
      <p style="font-size:14px;line-height:1.7;color:#2f2f2f;margin:8px 0 14px;"><strong>为什么重要：</strong>{why}</p>
      <a href="{html.escape(item.url)}" style="display:inline-block;background:#111827;color:#ffffff;text-decoration:none;padding:9px 14px;border-radius:6px;font-size:13px;font-weight:700;">阅读原文</a>
    </div>
    """


def render_section(title: str, items: List[BriefItem], tz: Any) -> str:
    if not items:
        return ""
    cards = "\n".join(render_item_card(item, tz) for item in items)
    return f"""
    <h2 style="font-size:18px;line-height:1.4;color:#111827;margin:26px 0 10px;border-bottom:1px solid #e7e2d8;padding-bottom:8px;">{html.escape(title)}</h2>
    {cards}
    """


def build_html_email(items: List[BriefItem], stats: RunStats, tz: Any) -> str:
    generated_at = datetime.now(timezone.utc)
    date_label = generated_at.astimezone(tz).strftime("%Y-%m-%d")
    top_items = items[:5]
    remaining = items[5:]
    section_html = []
    for section, _ in SECTION_RULES:
        section_items = [item for item in remaining if item.section == section]
        section_html.append(render_section(section, section_items, tz))

    suggestions = generate_suggestions(items)
    suggestions_html = "".join(
        f"<li style='margin:8px 0;line-height:1.7;'>{html.escape(suggestion)}</li>"
        for suggestion in suggestions
    )
    top_html = "\n".join(render_item_card(item, tz, rank=index + 1) for index, item in enumerate(top_items))
    run_id = os.getenv("GITHUB_RUN_ID", "local")
    run_time = os.getenv("GITHUB_RUN_ATTEMPT", "local")
    failures = ", ".join(stats.failures) if stats.failures else "无"

    return f"""<!doctype html>
<html>
<body style="margin:0;padding:0;background:#f5f2ec;font-family:Arial,'Microsoft YaHei',sans-serif;color:#161616;">
  <div style="max-width:720px;margin:0 auto;padding:20px 12px;">
    <div style="background:#fffaf2;border:1px solid #e7e2d8;border-radius:8px;padding:20px;">
      <h1 style="font-size:24px;line-height:1.3;margin:0;color:#111827;">AI Daily Brief｜{date_label}</h1>
      <p style="font-size:13px;line-height:1.7;color:#5f5f5f;margin:10px 0 0;">
        数据抓取时间：{html.escape(format_date(generated_at, tz))} · 入选内容数量：{len(items)}
      </p>
    </div>

    <h2 style="font-size:18px;line-height:1.4;color:#111827;margin:26px 0 10px;border-bottom:1px solid #e7e2d8;padding-bottom:8px;">今日最重要 5 条</h2>
    {top_html}

    {''.join(section_html)}

    <h2 style="font-size:18px;line-height:1.4;color:#111827;margin:26px 0 10px;border-bottom:1px solid #e7e2d8;padding-bottom:8px;">今日建议</h2>
    <div style="border:1px solid #e7e2d8;border-radius:8px;padding:16px;background:#ffffff;">
      <ol style="font-size:14px;color:#2f2f2f;padding-left:22px;margin:0;">{suggestions_html}</ol>
    </div>

    <div style="font-size:12px;line-height:1.8;color:#666;margin:24px 0 0;padding:16px;border-top:1px solid #e7e2d8;">
      数据抓取时间：{html.escape(format_date(generated_at, tz))}<br>
      抓取源数量：{stats.total_sources}<br>
      成功抓取源数量：{stats.success_sources}<br>
      失败源数量：{stats.failed_sources}<br>
      失败来源：{html.escape(failures)}<br>
      入选内容数量：{stats.selected_items}<br>
      GitHub Actions 运行时间：run_id={html.escape(run_id)}, attempt={html.escape(run_time)}
    </div>
  </div>
</body>
</html>"""


def build_text_email(items: List[BriefItem], stats: RunStats, tz: Any) -> str:
    generated_at = datetime.now(timezone.utc)
    lines = [
        f"AI Daily Brief｜{generated_at.astimezone(tz).strftime('%Y-%m-%d')}",
        f"数据抓取时间：{format_date(generated_at, tz)}",
        f"入选内容数量：{len(items)}",
        "",
    ]
    for index, item in enumerate(items, 1):
        lines.extend(
            [
                f"{index}. {item.title}",
                f"来源：{item.source_name}｜发布时间：{format_date(item.published_at, tz)}",
                f"摘要：{item.chinese_summary}",
                f"为什么重要：{item.why_important}",
                f"链接：{item.url}",
                "",
            ]
        )
    lines.extend(
        [
            f"抓取源数量：{stats.total_sources}",
            f"成功抓取源数量：{stats.success_sources}",
            f"失败源数量：{stats.failed_sources}",
            f"入选内容数量：{stats.selected_items}",
        ]
    )
    return "\n".join(lines)


def send_email(subject: str, html_body: str, text_body: str) -> None:
    required = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError(f"Missing required mail environment variables: {', '.join(missing)}")

    smtp_host = os.environ["SMTP_HOST"]
    smtp_port = int(os.environ["SMTP_PORT"])
    smtp_user = os.environ["SMTP_USER"]
    smtp_password = os.environ["SMTP_PASSWORD"]
    mail_from = os.environ["MAIL_FROM"]
    mail_to = os.environ["MAIL_TO"]

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = mail_from
    message["To"] = mail_to
    message["Date"] = format_datetime(datetime.now(timezone.utc))
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_password)
            server.send_message(message)
        logging.info("Email sent successfully to configured MAIL_TO.")
    except Exception as exc:
        logging.error("Failed to send email via Gmail SMTP: %s", exc)
        raise


def positive_int(value: Optional[str], default: int) -> int:
    if not value:
        return default
    try:
        return max(1, int(value))
    except ValueError:
        return default


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate and send an AI Daily Brief email.")
    parser.add_argument("--sources", default="sources.yml", help="Path to sources.yml")
    parser.add_argument("--dry-run", action="store_true", help="Generate the brief but do not send email")
    parser.add_argument("--print-html", action="store_true", help="Print generated HTML email")
    parser.add_argument("--print-text", action="store_true", help="Print generated text email")
    parser.add_argument("--lookback-hours", type=int, default=DEFAULT_LOOKBACK_HOURS)
    parser.add_argument("--max-items", type=int, default=None)
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    configure_logging()
    args = parse_args()
    timezone_name = os.getenv("TIMEZONE") or "Asia/Tokyo"
    tz = date_tz.gettz(timezone_name) or date_tz.gettz("Asia/Tokyo")
    max_items = args.max_items or positive_int(os.getenv("MAX_ITEMS"), DEFAULT_MAX_ITEMS)
    max_items = max(8, min(max_items, 12))
    started_at = datetime.now(timezone.utc)
    stats = RunStats(started_at=started_at)

    try:
        sources = load_sources(args.sources)
        items = fetch_all_items(sources, args.lookback_hours, stats)
        selected = select_items(items, sources, max_items)
        stats.selected_items = len(selected)
        if not selected:
            logging.warning("No items selected; creating an empty brief.")
        enrich_summaries(selected)

        html_body = build_html_email(selected, stats, tz)
        text_body = build_text_email(selected, stats, tz)
        subject = f"AI Daily Brief｜{datetime.now(tz).strftime('%Y-%m-%d')}"

        if args.print_text:
            print(text_body)
        if args.print_html:
            print(html_body)

        if args.dry_run:
            logging.info("Dry-run mode enabled; email was not sent.")
            return 0

        send_email(subject, html_body, text_body)
        return 0
    except Exception as exc:
        logging.exception("Daily brief job failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
