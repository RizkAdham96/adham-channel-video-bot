"""Find recent ad-platform news worth a video.

Every feed is optional: a feed that is down or changes format is logged and
skipped, so one broken source never stops the run.
"""

from __future__ import annotations

import hashlib
import json
import html
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

FEEDS: tuple[tuple[str, str], ...] = (
    ("PPC Land", "https://ppc.land/rss/"),
    ("Social Media Today", "https://www.socialmediatoday.com/feeds/news/"),
    ("Google Ads & Commerce", "https://blog.google/products/ads-commerce/rss/"),
    ("Search Engine Land", "https://searchengineland.com/feed"),
    ("Blog du Modérateur", "https://www.blogdumoderateur.com/feed/"),
    ("Siècle Digital", "https://siecledigital.fr/feed/"),
)

# A story must name a platform AND be about ads or business use of it.
PLATFORM_RE = re.compile(
    r"\b(meta|facebook|instagram|whatsapp|threads|tiktok|google ads|google|youtube|"
    r"performance max|pmax|advantage\+?|demand gen|merchant center|gemini)\b",
    re.IGNORECASE,
)
ADS_RE = re.compile(
    r"\b(ads?|advertis\w*|advertiser\w*|publicit\w*|annonce\w*|annonceur\w*|campaign\w*|"
    r"campagne\w*|ad manager|ads manager|creative\w*|créa\w*|targeting|ciblage|bidding|"
    r"enchères?|conversion\w*|reach|portée|algorithm\w*|algorithme\w*|business|entreprise\w*|"
    r"shop\w*|commerce|marketers?|marketing|creators?|créateurs?|reels?|lead\w*)\b",
    re.IGNORECASE,
)
# PPC Land and others also cover games, TV and hardware.
EXCLUDE_RE = re.compile(
    r"\b(xbox|playstation|ps5|ps portal|nintendo|switch 2|steam|netflix|controller|manette|"
    r"lawsuit|antitrust|procès|earnings|résultats financiers|stock|layoffs?|licenciements?)\b",
    re.IGNORECASE,
)

MAX_AGE_DAYS = 7


@dataclass(frozen=True)
class Story:
    topic_id: str
    title: str
    url: str
    source: str
    summary: str
    published: datetime


def _fetch(url: str, timeout: int = 25) -> bytes:
    request = Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
    })
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def clean_text(value: str) -> str:
    value = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", value or "", flags=re.S | re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def topic_id_for(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode("utf-8")).hexdigest()[:16]


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _child_text(node: ET.Element, *names: str) -> str:
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1].lower()
        if tag in names:
            if tag == "link" and child.get("href"):
                return child.get("href", "")
            if child.text:
                return child.text
    return ""


def parse_feed(raw: bytes, source: str) -> list[Story]:
    root = ET.fromstring(raw)
    stories: list[Story] = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag not in {"item", "entry"}:
            continue
        title = clean_text(_child_text(node, "title"))
        link = _child_text(node, "link").strip()
        published = _date(_child_text(node, "pubdate", "published", "updated", "date"))
        summary = clean_text(_child_text(node, "description", "summary", "encoded", "content"))[:1200]
        if not title or not link or not published:
            continue
        stories.append(Story(topic_id_for(link), title, link, source, summary, published))
    return stories


def is_relevant(story: Story) -> bool:
    text = f"{story.title} {story.summary[:400]}"
    if EXCLUDE_RE.search(story.title):
        return False
    return bool(PLATFORM_RE.search(text) and ADS_RE.search(text))


def find_stories(
    used_ids: set[str],
    *,
    now: datetime | None = None,
    feeds: tuple[tuple[str, str], ...] = FEEDS,
    fetch=_fetch,
    log=lambda message: print(message, file=sys.stderr),
) -> list[Story]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    seen: set[str] = set()
    found: list[Story] = []
    for source, url in feeds:
        try:
            stories = parse_feed(fetch(url), source)
        except Exception as exc:  # one broken feed must not stop the run
            log(f"feed skipped: {source} ({exc.__class__.__name__}: {exc})")
            continue
        kept = 0
        for story in stories:
            if story.published < cutoff or story.topic_id in used_ids or story.topic_id in seen:
                continue
            if not is_relevant(story):
                continue
            seen.add(story.topic_id)
            found.append(story)
            kept += 1
        log(f"feed ok: {source} ({len(stories)} items, {kept} relevant)")
    found.sort(key=lambda s: s.published, reverse=True)
    return found


def fetch_article_text(url: str, fallback: str = "", fetch=_fetch, limit: int = 7000) -> str:
    """Readable text of the article, or the feed summary if the page is blocked."""
    try:
        raw = fetch(url).decode("utf-8", errors="replace")
    except Exception:
        return fallback
    # Many news sites put the full text in their structured data.
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', raw, flags=re.S | re.I):
        body_match = re.search(r'"articleBody"\s*:\s*"((?:[^"\\]|\\.)*)"', block, flags=re.S)
        if body_match:
            try:
                text = clean_text(json.loads(f'"{body_match.group(1)}"'))
            except ValueError:
                text = ""
            if len(text) >= 400:
                return text[:limit]
    match = re.search(r"<article[^>]*>(.*?)</article>", raw, flags=re.S | re.I)
    body = match.group(1) if match else raw
    body = re.sub(r"<(nav|header|footer|aside|form)[^>]*>.*?</\1>", " ", body, flags=re.S | re.I)
    paragraphs = [clean_text(p) for p in re.findall(r"<(?:p|li|h2|h3)[^>]*>(.*?)</(?:p|li|h2|h3)>", body, flags=re.S | re.I)]
    text = " ".join(p for p in paragraphs if len(p) > 30)
    if len(text) < 400:
        return fallback if len(fallback) > len(text) else text
    return text[:limit]
