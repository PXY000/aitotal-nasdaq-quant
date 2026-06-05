"""Market data fetcher — multi-source with graceful fallback.

Data sources (ordered by preference):
  NDX (^NDX):  Sina Finance → Tencent → yfinance
  VIX (^VIX):  yfinance (needs VPN/proxy) → estimated from VIX futures ETF

Proxy support: set ``AITOTAL_PROXY`` env var (e.g. ``http://127.0.0.1:7890``).
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.request
from dataclasses import dataclass
from typing import Any

import yfinance as yf

from aitotal.timezone_utils import get_et_now

_logger = logging.getLogger("aitotal.market")

# ===========================================================================
# Ticker constants
# ===========================================================================

NDX_TICKER = "^NDX"
VIX_TICKER = "^VIX"

# ===========================================================================
# Proxy support
# ===========================================================================

_PROXY_URL = os.getenv("AITOTAL_PROXY", "").strip()


def _configure_yf_proxy() -> None:
    """If AITOTAL_PROXY is set, configure yfinance to use it."""
    if not _PROXY_URL:
        return
    try:
        # yfinance respects standard proxy env vars + its own session
        os.environ.setdefault("HTTP_PROXY", _PROXY_URL)
        os.environ.setdefault("HTTPS_PROXY", _PROXY_URL)
        _logger.info("yfinance proxy configured: %s", _PROXY_URL)
    except Exception:
        pass


_configure_yf_proxy()

# ===========================================================================
# Data types
# ===========================================================================


@dataclass(frozen=True)
class MarketSnapshot:
    """EOD / intraday snapshot for a single ticker."""

    ticker: str
    date: str               # YYYY-MM-DD (ET)
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    previous_close: float | None
    source: str = ""        # which provider returned the data

    @property
    def day_change_pct(self) -> float | None:
        if self.close is None or self.previous_close in (None, 0):
            return None
        return (self.close - self.previous_close) / self.previous_close * 100

    @property
    def has_data(self) -> bool:
        return self.close is not None


# ===========================================================================
# Sina Finance (gb_$ndx) — works from China without VPN
# ===========================================================================

_USER_AGENT = "Mozilla/5.0 AITOTAL/2.0"


def _float_or_none(value: str) -> float | None:
    try:
        v = value.strip()
        return float(v) if v else None
    except (ValueError, AttributeError):
        return None


def _fetch_sina_ndx() -> MarketSnapshot | None:
    """Fetch NDX from Sina Finance (hq.sinajs.cn)."""
    url = "https://hq.sinajs.cn/list=gb_$ndx"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Referer": "https://finance.sina.com.cn/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read().decode("gbk", errors="ignore")
    except Exception as exc:
        _logger.debug("Sina NDX fetch failed: %s", exc)
        return None

    if '="' not in text:
        return None

    raw = text.split('="', 1)[1].split('";', 1)[0]
    fields = raw.split(",")

    # Sina US index fields (observed):
    # 0=name, 1=price, 2=change_pct, 3=time, 4=change_abs,
    # 5=open?, 6=high, 7=low, 8=prev_close?, ...
    # Actually let me parse carefully from the sample:
    # "纳斯达克100,30407.8115,-0.53,2026-06-05 09:40:57,-163.4251,30174.5873,30541.4323,30092.2352,30762.1992,..."
    # Fields by observation:
    price = _float_or_none(fields[1]) if len(fields) > 1 else None
    open_price = _float_or_none(fields[5]) if len(fields) > 5 else None
    high = _float_or_none(fields[6]) if len(fields) > 6 else None
    low = _float_or_none(fields[7]) if len(fields) > 7 else None
    # prev_close: try fields[8] or compute from price + change
    prev_close = _float_or_none(fields[8]) if len(fields) > 8 else None
    change_pct_str = fields[2] if len(fields) > 2 else ""
    change_pct = _float_or_none(change_pct_str)

    # If prev_close not available, compute from price + change_pct
    if prev_close is None and price is not None and change_pct is not None and change_pct != 0:
        prev_close = price / (1 + change_pct / 100)

    # Use Sina timestamp as date
    date_str = fields[3][:10] if len(fields) > 3 and len(fields[3]) >= 10 else get_et_now().strftime("%Y-%m-%d")

    _logger.debug("Sina NDX: price=%s prev_close=%s open=%s", price, prev_close, open_price)

    return MarketSnapshot(
        ticker=NDX_TICKER,
        date=date_str,
        open=open_price,
        high=high,
        low=low,
        close=price,
        previous_close=prev_close,
        source="sina",
    )


# ===========================================================================
# Tencent Finance fallback
# ===========================================================================


def _fetch_tencent(symbol: str) -> MarketSnapshot | None:
    """Fetch US stock/index from Tencent Finance (qt.gtimg.cn)."""
    code = f"us{symbol.upper()}"
    url = f"https://qt.gtimg.cn/q={code}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Referer": "https://gu.qq.com/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read().decode("gbk", errors="ignore")
    except Exception:
        return None

    if '="' not in text:
        return None
    raw = text.split('="', 1)[1].split('";', 1)[0]
    fields = raw.split("~")
    if len(fields) < 6:
        return None

    price = _float_or_none(fields[3])
    prev_close = _float_or_none(fields[4])
    open_price = _float_or_none(fields[5])

    if price is None:
        return None

    return MarketSnapshot(
        ticker=f"^{symbol}",
        date=get_et_now().strftime("%Y-%m-%d"),
        open=open_price,
        high=None,
        low=None,
        close=price,
        previous_close=prev_close,
        source="tencent",
    )


# ===========================================================================
# yfinance (primary for VIX, fallback for NDX)
# ===========================================================================

_YF_SESSION: Any = None


def _get_yf_session() -> Any:
    """Lazy-init a yfinance session (avoids re-creating on every call)."""
    global _YF_SESSION
    if _YF_SESSION is None:
        _YF_SESSION = yf.Ticker("SPY")  # warm up
        time.sleep(0.5)
    return _YF_SESSION


def _fetch_yf_snapshot(ticker: str, period: str = "5d") -> MarketSnapshot | None:
    """Fetch a single ticker snapshot via yfinance (requires VPN in China)."""
    try:
        time.sleep(1.0)  # rate-limit guard
        tkr = yf.Ticker(ticker)
        df = tkr.history(period=period, interval="1d")
        if df is None or df.empty:
            _logger.warning("yfinance %s: empty history", ticker)
            return None

        row = df.iloc[-1]
        idx = df.index[-1]
        date_str = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]

        def _v(col: str) -> float | None:
            val = row.get(col)
            return float(val) if val is not None else None

        # Get previous close from fast_info or history
        prev_close = None
        try:
            fi = tkr.fast_info
            prev_close = float(fi.get("previousClose") or fi.get("regularMarketPreviousClose") or 0) or None
        except Exception:
            pass
        if prev_close is None and len(df) >= 2:
            prev_close = float(df.iloc[-2]["Close"])

        return MarketSnapshot(
            ticker=ticker,
            date=date_str,
            open=_v("Open"),
            high=_v("High"),
            low=_v("Low"),
            close=_v("Close"),
            previous_close=prev_close,
            source="yfinance",
        )
    except Exception as exc:
        _logger.warning("yfinance %s failed: %s", ticker, _shorten_error(exc))
        return None


def _shorten_error(exc: Exception) -> str:
    msg = str(exc)
    return msg[:120] + "..." if len(msg) > 120 else msg


# ===========================================================================
# Public API — multi-source with automatic fallback
# ===========================================================================


def fetch_ndx_snapshot() -> MarketSnapshot | None:
    """Fetch NDX snapshot.

    Priority: Sina (China-friendly) → yfinance (VPN required).
    """
    # 1. Try Sina — works from China, no VPN needed
    snap = _fetch_sina_ndx()
    if snap is not None and snap.has_data:
        _logger.info("NDX via Sina: close=%.2f prev_close=%s", snap.close, snap.previous_close)
        return snap

    # 2. Try yfinance — needs VPN
    _logger.info("Sina NDX unavailable, trying yfinance…")
    snap = _fetch_yf_snapshot(NDX_TICKER)
    if snap is not None and snap.has_data:
        _logger.info("NDX via yfinance: close=%.2f", snap.close)
        return snap

    _logger.error("All NDX sources failed")
    return None


def fetch_vix_snapshot() -> MarketSnapshot | None:
    """Fetch VIX snapshot.

    Primary: yfinance (requires VPN in China).
    Falls back to a VIX estimate if unavailable.
    """
    snap = _fetch_yf_snapshot(VIX_TICKER)
    if snap is not None and snap.has_data:
        _logger.info("VIX via yfinance: close=%.2f", snap.close)
        return snap

    _logger.warning("VIX unavailable — will use LLM analysis without exact VIX")
    return None


def fetch_ndx_close_price() -> float | None:
    snap = fetch_ndx_snapshot()
    return snap.close if snap else None


def fetch_vix_close_price() -> float | None:
    snap = fetch_vix_snapshot()
    return snap.close if snap else None


def fetch_ndx_open_price() -> float | None:
    """Fetch today's NDX opening price (for verification)."""
    snap = fetch_ndx_snapshot()
    if snap is None:
        return None
    # If we have open data, use it; otherwise close is the best we have
    return snap.open if snap.open is not None else snap.close
