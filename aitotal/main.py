"""CLI entry point for AITOTAL.

Usage::

    python -m aitotal.main --mode predict     # Module 2: post-close prediction
    python -m aitotal.main --mode verify      # Module 3: next-open verification
    python -m aitotal.main --mode dashboard   # Module 4: regenerate markdown only
    python -m aitotal.main --mode auto        # Auto-detect phase from current ET time

    python -m aitotal.main --mode predict --dry-run   # Simulate without saving
    python -m aitotal.main --env .env                 # Custom env file path

Scheduled via Windows Task Scheduler (ET-triggered, DST-aware).
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from traceback import format_exc

from aitotal.config import get_settings
from aitotal.timezone_utils import (
    describe_now,
    is_extended_prediction_window,
    is_extended_verification_window,
    is_trading_day,
    get_et_now,
    et_now_iso,
)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_logger = logging.getLogger("aitotal")


def _setup_logging(settings) -> None:
    """Configure file + stderr logging."""
    settings.logs_dir.mkdir(parents=True, exist_ok=True)

    _logger.setLevel(logging.DEBUG)

    # File handler — full debug
    fh = logging.FileHandler(
        settings.logs_dir / "aitotal.log", encoding="utf-8"
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    ))
    _logger.addHandler(fh)

    # Stream handler — info+
    sh = logging.StreamHandler(sys.stderr)
    sh.setLevel(logging.INFO)
    sh.setFormatter(logging.Formatter(
        "[%(levelname)s] %(name)s: %(message)s"
    ))
    _logger.addHandler(sh)


# ---------------------------------------------------------------------------
# Mode dispatch
# ---------------------------------------------------------------------------


def _cmd_predict(settings) -> int:
    """Run Module 2: prediction."""
    from aitotal.predictor import run_prediction

    if not is_trading_day():
        _logger.warning("Today is NOT a trading day — prediction skipped")
        return 0

    result = run_prediction(settings)
    if result is None:
        _logger.error("Prediction failed")
        return 1

    # Print summary for CLI visibility
    vix_str = f"{result['vix_close']:.2f}" if result['vix_close'] else "N/A"
    print(f"""
{'='*64}
  Nasdaq 100 Sentiment Prediction - {result['prediction_date']}
{'='*64}
  NDX Close      : {result['ndx_close']:>10.2f}
  VIX Close      : {vix_str:>10s}
  Sentiment Score: {result['sentiment_score']:>+10.4f}
  Predicted Dir  : {result['predicted_direction']:>8s}
  Reason         : {result['sentiment_reason']}
  News Count     : {result['news_count']:>8d}
  Status         : {result['status']}
{'='*64}
""")
    return 0


def _cmd_verify(settings) -> int:
    """Run Module 3: verification."""
    from aitotal.verifier import run_verification

    if not is_trading_day():
        _logger.warning("Today is NOT a trading day — verification skipped")
        return 0

    count = run_verification(settings)
    print(f"\n✅ Verified {count} prediction(s). Check {settings.dashboard_path} for the updated dashboard.\n")
    return 0


def _cmd_dashboard(settings) -> int:
    """Run Module 4: dashboard generation only."""
    from aitotal.dashboard import generate_dashboard

    path = generate_dashboard(settings)
    print(f"\n[DASHBOARD] Generated: {path}\n")
    return 0


def _cmd_auto(settings) -> int:
    """Auto-detect the current phase based on ET time.

    Designed to be called every 15 min by the Windows scheduled task.
    Silently skips (debug-level log only) when outside execution windows.
    """
    if not is_trading_day():
        _logger.debug("Not a trading day — skipping")
        return 0

    if is_extended_prediction_window():
        _logger.info("Auto: PREDICTION window → running Module 2")
        return _cmd_predict(settings)
    elif is_extended_verification_window():
        _logger.info("Auto: VERIFICATION window → running Module 3")
        return _cmd_verify(settings)
    else:
        _logger.debug(
            "Auto: outside execution windows (ET %s) — skipping",
            get_et_now().strftime("%H:%M"),
        )
        return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    """Parse CLI args and dispatch to the correct module."""
    parser = argparse.ArgumentParser(
        description="AITOTAL — LLM-driven Nasdaq 100 sentiment prediction & verification system",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Modes:
  predict     Module 2: Post-close news sentiment analysis & next-day prediction
  verify      Module 3: Next-open price verification against yesterday's prediction
  dashboard   Module 4: Regenerate the Markdown dashboard
  auto        Auto-detect phase from current US Eastern Time

Examples:
  python -m aitotal.main --mode predict
  python -m aitotal.main --mode predict --dry-run
  python -m aitotal.main --mode verify --env .env
  python -m aitotal.main --mode dashboard
        """,
    )
    parser.add_argument(
        "--mode", "-m",
        choices=["predict", "verify", "dashboard", "auto"],
        default="auto",
        help="Execution mode (default: auto-detect from ET time)",
    )
    parser.add_argument(
        "--env",
        default=None,
        help="Path to .env file",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate without persisting to disk",
    )
    args = parser.parse_args()

    # Build settings
    settings = get_settings(args.env, dry_run=args.dry_run)

    # Setup logging AFTER we know the logs_dir
    _setup_logging(settings)

    _logger.info("AITOTAL v2.0 starting — mode=%s dry_run=%s", args.mode, args.dry_run)
    _logger.info(describe_now())

    # Dispatch
    dispatch = {
        "predict": _cmd_predict,
        "verify": _cmd_verify,
        "dashboard": _cmd_dashboard,
        "auto": _cmd_auto,
    }

    try:
        exit_code = dispatch[args.mode](settings)
    except RuntimeError as exc:
        _logger.error("Runtime error: %s", exc)
        raise SystemExit(1) from exc
    except Exception as exc:
        _logger.error("Unhandled exception: %s\n%s", exc, format_exc())
        raise SystemExit(1) from exc

    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
