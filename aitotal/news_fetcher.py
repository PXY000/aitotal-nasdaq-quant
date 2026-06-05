"""Multi-source financial news fetching.

Adapted from the Nasdaq News Daily Bot project. Fetches market-wide headlines
from Baidu News, Bing CN, East Money (东方财富), and CLS Telegraph (财联社).

No API keys required — all sources are publicly accessible RSS / JSON endpoints.
"""

from __future__ import annotations

import html
import json
import logging
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

_logger = logging.getLogger("aitotal.news")

# ===========================================================================
# Data model
# ===========================================================================


@dataclass(frozen=True)
class NewsItem:
    """A single news headline."""

    title: str
    source: str
    link: str = ""
    published: str = ""


# ===========================================================================
# HTTP helper
# ===========================================================================

_USER_AGENT = "Mozilla/5.0 AITOTAL/2.0"


def _fetch_url(url: str, timeout: int = 10) -> bytes:
    """GET *url*, return raw bytes."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ===========================================================================
# RSS-based individual stock news (kept for redundancy / future use)
# ===========================================================================


def fetch_baidu_news_for(query: str, limit: int = 5) -> list[NewsItem]:
    """Fetch Chinese-language news for *query* from Baidu News RSS."""
    q = urllib.parse.quote(query, encoding="utf-8")
    url = f"https://news.baidu.com/ns?word={q}&tn=newsrss&sr=0&cl=2&rn={limit}&ct=0"
    try:
        payload = _fetch_url(url)
        root = ET.fromstring(payload)
    except Exception:
        return []

    items: list[NewsItem] = []
    for item in root.findall("./channel/item")[:limit]:
        title = html.unescape(item.findtext("title", default="")).strip()
        if not title:
            continue
        items.append(NewsItem(
            title=title,
            source=item.findtext("source", default="百度新闻").strip() or "百度新闻",
            link=item.findtext("link", default="").strip(),
            published=item.findtext("pubDate", default="").strip(),
        ))
    return items


def fetch_bing_cn_news_for(query: str, limit: int = 5) -> list[NewsItem]:
    """Fetch Chinese-language news for *query* from Bing CN RSS."""
    q = urllib.parse.quote(query, encoding="utf-8")
    url = f"https://cn.bing.com/news/search?q={q}&format=rss&cc=cn"
    try:
        payload = _fetch_url(url)
        root = ET.fromstring(payload)
    except Exception:
        return []

    items: list[NewsItem] = []
    for item in root.findall("./channel/item")[:limit]:
        title = html.unescape(item.findtext("title", default="")).strip()
        if not title:
            continue
        items.append(NewsItem(
            title=title,
            source=item.findtext(
                "{http://www.bing.com/rss/search}NewsSource", default="Bing 新闻"
            ).strip() or "Bing 新闻",
            link=item.findtext("link", default="").strip(),
            published=item.findtext("pubDate", default="").strip(),
        ))
    return items


# ===========================================================================
# Market-wide JSON-API news (volume sources for index-level analysis)
# ===========================================================================


def fetch_eastmoney_news(limit: int = 80) -> list[NewsItem]:
    """Fetch broad market news from East Money (东方财富)."""
    trace = str(int(time.time() * 1000))
    url = (
        "https://np-listapi.eastmoney.com/comm/web/getNewsByColumns"
        f"?client=web&biz=web_news_col&column=350&pageSize={limit}&page=1&req_trace={trace}"
    )
    try:
        payload = _fetch_url(url, timeout=15)
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        _logger.debug("East Money fetch failed", exc_info=True)
        return []

    rows = (data.get("data") or {}).get("list") or []
    items: list[NewsItem] = []
    for row in rows[:limit]:
        title = html.unescape(str(row.get("title") or "")).strip()
        if not title:
            continue
        items.append(NewsItem(
            title=title,
            source=str(row.get("mediaName") or "东方财富"),
            link=str(row.get("uniqueUrl") or row.get("url") or ""),
            published=str(row.get("showTime") or ""),
        ))
    return items


def fetch_cls_telegraph(limit: int = 80) -> list[NewsItem]:
    """Fetch market telegraph headlines from CLS (财联社)."""
    url = f"https://www.cls.cn/nodeapi/telegraphList?app=CailianpressWeb&os=web&sv=8.4.6&rn={limit}"
    try:
        payload = _fetch_url(url, timeout=15)
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        _logger.debug("CLS fetch failed", exc_info=True)
        return []

    rows = (
        (data.get("data") or {}).get("roll_data")
        or (data.get("data") or {}).get("telegraphs")
        or []
    )
    items: list[NewsItem] = []
    for row in rows[:limit]:
        title = html.unescape(str(row.get("title") or row.get("content") or "")).strip()
        if not title:
            continue
        items.append(NewsItem(
            title=title,
            source="财联社",
            link=str(row.get("shareurl") or ""),
            published=str(row.get("time") or row.get("ctime") or ""),
        ))
    return items


# ===========================================================================
# Orchestration — fetch from all sources, deduplicate, return unified list
# ===========================================================================

# Top-cap Nasdaq symbols whose news is relevant to NDX index movement
_INDEX_DRIVER_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "AMZN", "META", "AVGO", "GOOGL", "TSLA",
    "COST", "NFLX", "AMD", "QCOM", "INTC", "ASML", "ARM",
]


def fetch_all_news(
    provider: str = "baidu",
    max_items: int = 120,
) -> list[NewsItem]:
    """Fetch a unified, deduplicated list of market-relevant news headlines.

    Strategy:
    1. Parallel fetch: index-driver stock news (Baidu CN + Bing CN) + market-wide news.
    2. Deduplicate by (title, source).
    3. Trim to *max_items*, prioritizing market-wide sources.

    Args:
        provider: ``"baidu"`` (default, domestic-friendly) or ``"google"``.
        max_items: Max headlines to return (controls LLM context cost).

    Returns:
        Flat list of ``NewsItem``, ready for LLM ingestion.
    """
    seen: set[tuple[str, str]] = set()
    all_items: list[NewsItem] = []

    def _add(items: list[NewsItem]) -> None:
        for item in items:
            key = (item.title, item.source)
            if key not in seen:
                seen.add(key)
                all_items.append(item)

    # ── Step 1: Market-wide news (richest signal for index-level analysis) ──
    _logger.info("Fetching market-wide news (East Money + CLS)…")
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = [
            ex.submit(fetch_eastmoney_news, 80),
            ex.submit(fetch_cls_telegraph, 80),
        ]
        for fut in as_completed(futures):
            _add(fut.result())
            time.sleep(0.05)

    _logger.info("Market-wide news: %d items (deduped so far)", len(all_items))

    # ── Step 2: Index-driver stock news (per-symbol, parallel) ──
    if provider != "google":
        fetchers = [fetch_baidu_news_for, fetch_bing_cn_news_for]
    else:
        # Google News RSS would be added here; skip for domestic users
        fetchers = []

    if fetchers:
        _logger.info("Fetching per-symbol news for %d index drivers…", len(_INDEX_DRIVER_SYMBOLS))
        with ThreadPoolExecutor(max_workers=12) as ex:
            futures = [
                ex.submit(fetcher, f"{sym} 美股 股票", 2)
                for fetcher in fetchers
                for sym in _INDEX_DRIVER_SYMBOLS
            ]
            for fut in as_completed(futures):
                _add(fut.result())
                time.sleep(0.02)

    _logger.info("Total unique headlines: %d", len(all_items))

    # ── Step 3: Trim to max_items, market-wide first ──
    market_wide = [it for it in all_items if it.source in ("东方财富", "财联社")]
    stock_news = [it for it in all_items if it.source not in ("东方财富", "财联社")]

    result = market_wide[: max_items * 7 // 10]  # 70% market-wide
    result += stock_news[: max_items - len(result)]  # 30% stock
    # If still under, pad from whatever is left
    if len(result) < max_items:
        remaining = [it for it in all_items if it not in result]
        result += remaining[: max_items - len(result)]

    _logger.info("Final news bundle: %d headlines for LLM", len(result))
    return result[:max_items]
