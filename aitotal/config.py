"""Configuration management — .env loading + frozen Settings object.

Environment variables use ``DEEPSEEK_`` prefix. For backward compatibility,
``OPENAI_API_KEY`` / ``OPENAI_BASE_URL`` / ``OPENAI_MODEL`` are also read
as fallbacks.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


# ---------------------------------------------------------------------------
# .env parser (zero-dependency, stdlib only)
# ---------------------------------------------------------------------------

def load_env_file(path: Path) -> None:
    """Parse ``.env`` into ``os.environ``; never overwrites existing vars."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().lstrip("﻿")  # strip BOM
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_env(*keys: str, default: str = "") -> str:
    """Return the first non-empty env var among *keys*, or *default*."""
    for k in keys:
        val = os.getenv(k, "").strip()
        if val:
            return val
    return default


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Settings:
    """Immutable configuration bundle for a single run."""

    # -- LLM (DeepSeek, OpenAI-compatible) --
    llm_api_key: str
    llm_base_url: str
    llm_model: str

    # -- News --
    news_provider: str          # "baidu" | "google"
    news_max_items: int         # max headlines fed to LLM

    # -- Paths --
    data_dir: Path
    predictions_log_path: Path
    dashboard_path: Path
    logs_dir: Path

    # -- Flags --
    dry_run: bool = False


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def get_settings(
    env_path: str | None = None,
    *,
    dry_run: bool = False,
) -> Settings:
    """Build a frozen ``Settings`` from environment variables.

    Priority for each LLM field:
      DEEPSEEK_*  →  OPENAI_* (fallback)  →  default.

    Args:
        env_path: Optional path to ``.env`` file.
        dry_run: If True, predictions are NOT persisted to disk.
    """
    if env_path:
        load_env_file(Path(env_path))
    load_env_file(Path(".env"))  # always try default .env

    data_dir = Path(os.getenv("AITOTAL_DATA_DIR", "data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    logs_dir = Path(os.getenv("AITOTAL_LOGS_DIR", "logs"))
    logs_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        # DEEPSEEK_* first, then OPENAI_* fallback, then hard default
        llm_api_key=_get_env("DEEPSEEK_API_KEY", "OPENAI_API_KEY"),
        llm_base_url=_get_env(
            "DEEPSEEK_BASE_URL", "OPENAI_BASE_URL",
            default="https://api.deepseek.com",
        ),
        llm_model=_get_env(
            "DEEPSEEK_MODEL", "OPENAI_MODEL",
            default="deepseek-chat",
        ),
        news_provider=os.getenv("NEWS_PROVIDER", "baidu").lower(),
        news_max_items=int(os.getenv("NEWS_MAX_ITEMS", "120")),
        data_dir=data_dir,
        predictions_log_path=data_dir / "predictions_log.json",
        dashboard_path=Path(os.getenv("AITOTAL_DASHBOARD_PATH", "【预测对账单】历史胜率统计.md")),
        logs_dir=logs_dir,
        dry_run=dry_run,
    )
