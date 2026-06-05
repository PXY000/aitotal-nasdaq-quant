"""Module 3 — Next-day open verification orchestrator.

Runs daily at 09:35–09:50 ET. Flow:
1. Load ``predictions_log.json``, find all "待验证" predictions
2. For each: fetch today's ^NDX open price, compare vs predicted close → actual direction
3. Mark as "已验证" with correctness verdict
4. Trigger dashboard refresh (Module 4)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from aitotal.config import Settings
from aitotal.market_data import fetch_ndx_open_price, fetch_ndx_snapshot
from aitotal.timezone_utils import et_now_iso

_logger = logging.getLogger("aitotal.verifier")


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------


def _load_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _save_log(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(records, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Verification logic
# ---------------------------------------------------------------------------


def _determine_direction(change_pct: float) -> str:
    """Map a percentage change to a direction label.

    Uses a ±0.15% dead-band for "平盘" to avoid micro-noise misclassification.
    """
    if change_pct > 0.15:
        return "上涨"
    elif change_pct < -0.15:
        return "下跌"
    else:
        return "平盘"


def _verify_one(pred: dict) -> dict | None:
    """Verify a single prediction. Returns the updated record, or None if data is unavailable."""
    pred_date = pred.get("prediction_date", "unknown")
    predicted_dir = pred.get("predicted_direction", "")
    pred_close = pred.get("ndx_close")

    _logger.info("Verifying prediction from %s (predicted: %s, close: %s)",
                 pred_date, predicted_dir, pred_close)

    # Fetch today's open price
    ndx = fetch_ndx_snapshot()
    if ndx is None or ndx.open is None:
        _logger.error("Cannot fetch NDX open price — verification aborted for %s", pred_date)
        return None

    open_price = ndx.open
    _logger.info("Today's NDX open: %.2f", open_price)

    # Calculate actual overnight change
    if pred_close is not None and pred_close > 0:
        actual_change = (open_price - pred_close) / pred_close * 100
    else:
        _logger.error("No close price in prediction record — cannot calculate change")
        return None

    actual_direction = _determine_direction(actual_change)
    is_correct = (predicted_dir == actual_direction)

    _logger.info(
        "Verification result: close=%.2f → open=%.2f (Δ%+.2f%%) actual=%s predicted=%s → %s",
        pred_close, open_price, actual_change, actual_direction, predicted_dir,
        "✅ 正确" if is_correct else "❌ 错误",
    )

    # Update record (return a new dict — don't mutate in place)
    verified = dict(pred)
    verified["status"] = "已验证"
    verified["verified_et"] = et_now_iso()
    verified["ndx_open_next_day"] = round(open_price, 2)
    verified["actual_change_pct"] = round(actual_change, 2)
    verified["actual_direction"] = actual_direction
    verified["is_correct"] = is_correct
    return verified


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_verification(settings: Settings) -> int:
    """Verify all unverified predictions.

    Returns the number of predictions that were verified.
    """
    _logger.info("=" * 60)
    _logger.info("Module 3: Post-Open Verification — %s", et_now_iso())
    _logger.info("=" * 60)

    records = _load_log(settings.predictions_log_path)
    pending = [i for i, rec in enumerate(records) if rec.get("status") == "待验证"]

    if not pending:
        _logger.info("No unverified predictions found — nothing to do")
        return 0

    _logger.info("Found %d unverified prediction(s)", len(pending))

    verified_count = 0
    for idx in pending:
        updated = _verify_one(records[idx])
        if updated is not None:
            records[idx] = updated
            verified_count += 1
        else:
            _logger.warning("Skipped verification for record %d (data unavailable)", idx)

    # Persist
    if not settings.dry_run and verified_count > 0:
        _save_log(settings.predictions_log_path, records)
        _logger.info("Updated %d record(s) saved → %s", verified_count, settings.predictions_log_path)

        # Trigger dashboard refresh
        from aitotal.dashboard import generate_dashboard
        generate_dashboard(settings)
    elif settings.dry_run:
        _logger.info("DRY RUN — verification results NOT saved")
    else:
        _logger.info("No records were updated")

    return verified_count
