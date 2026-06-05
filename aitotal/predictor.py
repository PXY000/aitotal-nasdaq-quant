"""Module 2 — Post-close prediction orchestrator.

Runs daily at 16:15–16:30 ET. Flow:
1. Fetch market-wide + index-driver news
2. Fetch ^NDX close & ^VIX close via yfinance
3. Ask LLM to score sentiment & predict next-day open direction
4. Persist prediction to ``predictions_log.json`` (status: "待验证")
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from aitotal.config import Settings
from aitotal.llm_analyzer import analyze_sentiment
from aitotal.market_data import fetch_ndx_close_price, fetch_ndx_snapshot, fetch_vix_close_price
from aitotal.news_fetcher import fetch_all_news
from aitotal.timezone_utils import et_now_iso

_logger = logging.getLogger("aitotal.predictor")


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------


def _load_log(path: Path) -> list[dict]:
    """Load the predictions log, returning [] if missing or corrupt."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        _logger.warning("predictions_log.json corrupt — starting fresh")
        return []


def _save_log(path: Path, records: list[dict]) -> None:
    """Atomically write the predictions log (write-then-rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(records, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_prediction(settings: Settings) -> dict | None:
    """Execute a full prediction cycle.

    Returns the new prediction dict, or ``None`` on failure.
    In ``dry_run`` mode the prediction is logged but NOT persisted.
    """
    _logger.info("=" * 60)
    _logger.info("Module 2: Post-Close Prediction — %s", et_now_iso())
    _logger.info("=" * 60)

    # ── Step 1: Fetch market data ─────────────────────────────────────────
    _logger.info("Fetching NDX & VIX market data…")
    ndx = fetch_ndx_snapshot()
    vix_close = fetch_vix_close_price()

    if ndx is None or ndx.close is None:
        _logger.error("Failed to fetch NDX close price — aborting prediction")
        return None

    ndx_close = ndx.close
    ndx_change = ndx.day_change_pct

    _logger.info(
        "NDX close=%.2f (Δ%s)  VIX close=%s",
        ndx_close,
        f"{ndx_change:+.2f}%" if ndx_change is not None else "N/A",
        f"{vix_close:.2f}" if vix_close else "N/A",
    )

    # ── Step 2: Fetch news ────────────────────────────────────────────────
    _logger.info("Fetching news (provider=%s, max=%d)…", settings.news_provider, settings.news_max_items)
    news = fetch_all_news(
        provider=settings.news_provider,
        max_items=settings.news_max_items,
    )

    if not news:
        _logger.error("No news fetched — aborting prediction")
        return None

    # ── Step 3: LLM sentiment analysis ────────────────────────────────────
    _logger.info("Sending %d headlines to LLM for sentiment analysis…", len(news))
    result = analyze_sentiment(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        ndx_close=ndx_close,
        vix_close=vix_close if vix_close else 0.0,
        ndx_change_pct=ndx_change,
        news_items=news,
    )

    if result is None:
        _logger.error("LLM analysis failed — aborting prediction")
        return None

    # ── Step 4: Build prediction record ───────────────────────────────────
    prediction: dict = {
        "prediction_date": ndx.date,
        "created_et": et_now_iso(),
        "ndx_close": round(ndx_close, 2),
        "ndx_change_pct": round(ndx_change, 2) if ndx_change is not None else None,
        "vix_close": round(vix_close, 2) if vix_close else None,
        "sentiment_score": round(result.sentiment_score, 4),
        "sentiment_reason": result.sentiment_reason,
        "predicted_direction": result.predicted_direction,
        "news_count": len(news),
        "news_headlines": [n.title for n in news[:30]],  # Keep top 30 for audit trail
        "status": "待验证",
        "verified_et": None,
        "ndx_open_next_day": None,
        "actual_change_pct": None,
        "actual_direction": None,
        "is_correct": None,
    }

    _logger.info("Prediction ready: direction=%s score=%.2f reason=%s",
                 result.predicted_direction, result.sentiment_score, result.sentiment_reason)

    # ── Step 5: Persist ───────────────────────────────────────────────────
    if not settings.dry_run:
        records = _load_log(settings.predictions_log_path)
        records.append(prediction)
        _save_log(settings.predictions_log_path, records)
        _logger.info("Prediction saved → %s (total records: %d)",
                      settings.predictions_log_path, len(records))
    else:
        _logger.info("DRY RUN — prediction NOT saved to disk")

    return prediction
