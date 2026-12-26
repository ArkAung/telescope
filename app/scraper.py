"""Generic public web-feed image scraper using attribute and substring HTML selectors."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}

_URL_IN_STYLE_RE = re.compile(r"background-image\s*:\s*url\(\s*['\"]?([^'\")]+)['\"]?\s*\)")
_POST_ID_RE = re.compile(r"/(\d+)$")


@dataclass
class ScrapedPost:
    post_id: int
    source_name: str
    source_url: str
    posted_at: str | None
    caption: str = ""
    context_caption: str = ""
    photo_urls: list[str] = field(default_factory=list)
    photo_message_urls: list[str] = field(default_factory=list)
    document_titles: list[str] = field(default_factory=list)


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _derive_source_name(feed_url: str) -> str:
    parsed = urlparse(feed_url)
    path_parts = [p for p in parsed.path.split("/") if p]
    if path_parts:
        return path_parts[-1]
    return parsed.netloc or "feed"


def parse_feed_html(html: str, feed_url: str) -> tuple[list[ScrapedPost], str | None]:
    """Parse a public web-feed HTML page into posts and an optional previous-page URL."""
    soup = BeautifulSoup(html, "lxml")
    posts: list[ScrapedPost] = []
    source_name = _derive_source_name(feed_url)

    for msg in soup.select("[data-post]"):
        data_post = msg.get("data-post", "")
        id_match = _POST_ID_RE.search(data_post)
        if not id_match:
            continue
        post_id = int(id_match.group(1))

        date_link = msg.select_one('a[class*="message_date"][href]')
        source_url = urljoin(feed_url, date_link["href"]) if date_link else urljoin(feed_url, f"/{data_post}")

        time_el = msg.select_one("time[datetime]")
        posted_at = time_el.get("datetime") if time_el else None

        text_el = msg.select_one('[class*="message_text"]')
        caption = text_el.get_text(" ", strip=True) if text_el else ""

        # Strictly extract attachment photo wraps (never profile/avatar images)
        photo_urls: list[str] = []
        photo_message_urls: list[str] = []
        seen_urls: set[str] = set()
        for photo_wrap in msg.select('a[class*="photo_wrap"][style]'):
            style = photo_wrap.get("style", "")
            m = _URL_IN_STYLE_RE.search(style)
            if m:
                url = m.group(1)
                if url not in seen_urls:
                    seen_urls.add(url)
                    photo_urls.append(url)
                    href = photo_wrap.get("href")
                    msg_url = urljoin(feed_url, href) if href else source_url
                    photo_message_urls.append(msg_url)

        doc_titles = [
            el.get_text(strip=True)
            for el in msg.select('[class*="document_title"]')
            if el.get_text(strip=True)
        ]

        posts.append(
            ScrapedPost(
                post_id=post_id,
                source_name=source_name,
                source_url=source_url,
                posted_at=posted_at,
                caption=caption,
                photo_urls=photo_urls,
                photo_message_urls=photo_message_urls,
                document_titles=doc_titles,
            )
        )

    prev_link = soup.select_one('link[rel="prev"][href]')
    prev_href = prev_link.get("href") if prev_link else None
    if not prev_href:
        more_link = soup.select_one('a[href*="before="]')
        prev_href = more_link.get("href") if more_link else None

    prev_url = urljoin(feed_url, prev_href) if prev_href else None
    return posts, prev_url


def link_context_captions(posts: list[ScrapedPost], max_gap_seconds: int = 300) -> list[ScrapedPost]:
    """Attach preceding caption-only post text to photo groups posted within max_gap_seconds."""
    ordered = sorted(posts, key=lambda p: p.post_id)
    last_caption: str = ""
    last_dt: datetime | None = None

    for post in ordered:
        post_dt = _parse_iso_dt(post.posted_at)
        if post.caption:
            last_caption = post.caption
            last_dt = post_dt
            post.context_caption = post.caption
        elif post.photo_urls and last_caption:
            if post_dt and last_dt:
                gap = abs((post_dt - last_dt).total_seconds())
                if gap <= max_gap_seconds:
                    post.context_caption = last_caption
            else:
                post.context_caption = last_caption

    return ordered


def is_excluded_by_caption(caption: str, context_caption: str, patterns: str) -> bool:
    """Return True if any comma-separated pattern matches the post caption (case-insensitive)."""
    tokens = [p.strip().lower() for p in (patterns or "").split(",") if p.strip()]
    if not tokens:
        return False
    haystack = f"{caption or ''}\n{context_caption or ''}".lower()
    return any(tok in haystack for tok in tokens)


async def fetch_recent_posts(
    feed_url: str,
    max_pages: int = 2,
    stop_at_ids: set[int] | None = None,
    timeout: float = 20.0,
) -> list[ScrapedPost]:
    """Fetch recent posts from a paginated public web feed."""
    if not feed_url:
        return []

    url: str | None = feed_url
    collected: dict[int, ScrapedPost] = {}
    stop_ids = stop_at_ids or set()

    async with httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=timeout, follow_redirects=True) as client:
        for page_idx in range(max_pages):
            if not url:
                break
            logger.info("Fetching feed page %d: %s", page_idx + 1, url)
            resp = await client.get(url)
            resp.raise_for_status()

            page_posts, prev_url = parse_feed_html(resp.text, feed_url)
            if not page_posts:
                break

            all_known = True
            for post in page_posts:
                if post.post_id not in collected:
                    collected[post.post_id] = post
                if post.post_id not in stop_ids:
                    all_known = False

            # Stop early only after page 1 if every post on this page was already processed
            if stop_ids and all_known and page_idx > 0:
                break

            url = prev_url

    return link_context_captions(list(collected.values()))


async def download_image(
    url: str,
    timeout: float = 25.0,
    retries: int = 2,
    max_bytes: int = 15_000_000,
) -> bytes:
    """Download an image with URL scheme validation, size cap, and simple retry handling."""
    scheme = urlparse(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported image URL scheme: {scheme or 'empty'}")

    last_err: Exception | None = None
    async with httpx.AsyncClient(headers=DEFAULT_HEADERS, timeout=timeout, follow_redirects=True) as client:
        for attempt in range(retries + 1):
            try:
                resp = await client.get(url)
                resp.raise_for_status()
                raw_len = resp.headers.get("content-length")
                if raw_len:
                    try:
                        if int(raw_len) > max_bytes:
                            raise ValueError(f"Image Content-Length {raw_len} exceeds cap {max_bytes}")
                    except ValueError as size_err:
                        if "exceeds cap" in str(size_err):
                            raise
                if len(resp.content) > max_bytes:
                    raise ValueError(f"Image size {len(resp.content)} exceeds cap {max_bytes}")
                return resp.content
            except ValueError:
                raise
            except Exception as exc:  # pragma: no cover - network retry
                last_err = exc
                logger.warning("Image download attempt %d failed for %s: %s", attempt + 1, url, exc)
    assert last_err is not None
    raise last_err
