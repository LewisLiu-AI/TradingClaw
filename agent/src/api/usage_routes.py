"""LLM token usage stats aggregated from run artifacts.

Every AgentLoop attempt persists provider-reported token totals to
``agent/runs/<run_id>/llm_usage.json`` (see ``loop._record_llm_usage``).
This module folds those artifacts into day/week/month aggregates for the
Web UI settings card. Purely derived from on-disk artifacts — nothing is
written here, and estimates are never invented (missing artifacts simply
don't contribute).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import FastAPI, Depends
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_SCAN_CACHE_TTL_S = 30.0
# (expires_monotonic, daily, runs_scanned) — pure TTL cache. A key based on
# the runs/ dir mtime would miss in-place llm_usage.json updates inside
# existing run dirs, so freshness is bounded by TTL instead.
_scan_cache: Dict[str, Any] = {"expires": 0.0, "daily": {}, "runs_scanned": 0}

# Pydantic models (defined locally -- NO shared modules, per maintainer rule)


class UsageTotals(BaseModel):
    """Aggregate provider-reported token totals."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    calls: int = 0


class DailyUsage(BaseModel):
    """One local calendar day of provider-reported usage."""

    date: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    calls: int = 0


class ModelUsage(BaseModel):
    """Usage attributed to one provider/model pair over the window."""

    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    calls: int = 0


class LLMUsageStatsResponse(BaseModel):
    """Day/week/month token usage for the settings card."""

    generated_at: str
    today: UsageTotals
    this_week: UsageTotals
    this_month: UsageTotals
    daily: List[DailyUsage] = Field(default_factory=list)
    by_model: List[ModelUsage] = Field(default_factory=list)
    runs_scanned: int = 0
    window_days: int


# ---------------------------------------------------------------------------
# Host access + aggregation helpers
# ---------------------------------------------------------------------------


def _host():
    """Return the ``api_server`` module for late-access attribute reads."""
    return sys.modules.get("api_server") or sys.modules.get("agent.api_server")


def _totals_dict() -> Dict[str, int]:
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "calls": 0}


def _add_totals(target: Dict[str, int], source: Dict[str, Any]) -> None:
    target["input_tokens"] += int(source.get("input_tokens") or 0)
    target["output_tokens"] += int(source.get("output_tokens") or 0)
    target["total_tokens"] += int(source.get("total_tokens") or 0)
    target["calls"] += int(source.get("calls") or 0)


def _scan_usage_artifacts(runs_dir) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Fold every ``runs/*/llm_usage.json`` into per-day aggregate dicts.

    Returns ``(daily, runs_scanned)`` where ``daily`` maps ``YYYY-MM-DD``
    (the artifact's local modification date — a run crossing midnight is
    counted once, on its final day) to ``{totals, by_model}``.
    """
    daily: Dict[str, Dict[str, Any]] = {}
    scanned = 0
    if not runs_dir.exists():
        return daily, scanned
    with os.scandir(runs_dir) as entries:
        for entry in entries:
            if not entry.is_dir():
                continue
            artifact = os.path.join(entry.path, "llm_usage.json")
            try:
                day = (
                    datetime.fromtimestamp(os.path.getmtime(artifact), tz=timezone.utc)
                    .astimezone()
                    .date()
                    .isoformat()
                )
                with open(artifact, "r", encoding="utf-8") as fh:
                    payload = json.load(fh)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            totals = payload.get("totals")
            if not isinstance(totals, dict):
                continue
            scanned += 1
            bucket = daily.setdefault(day, {"totals": _totals_dict(), "by_model": {}})
            _add_totals(bucket["totals"], totals)
            model_key = (
                str(payload.get("provider") or "unknown"),
                str(payload.get("model") or "unknown"),
            )
            model_bucket = bucket["by_model"].setdefault(model_key, _totals_dict())
            _add_totals(model_bucket, totals)
    return daily, scanned


def _get_daily_aggregates(runs_dir) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Process-wide per-day aggregates with a short TTL cache."""
    now = time.monotonic()
    if now < _scan_cache["expires"]:
        return _scan_cache["daily"], _scan_cache["runs_scanned"]
    daily, scanned = _scan_usage_artifacts(runs_dir)
    _scan_cache["expires"] = now + _SCAN_CACHE_TTL_S
    _scan_cache["daily"] = daily
    _scan_cache["runs_scanned"] = scanned
    return daily, scanned


def _range_totals(daily: Dict[str, Dict[str, Any]], start, end) -> UsageTotals:
    totals = _totals_dict()
    for day, bucket in daily.items():
        day_date = datetime.strptime(day, "%Y-%m-%d").date()
        if start <= day_date <= end:
            _add_totals(totals, bucket["totals"])
    return UsageTotals(**totals)


def _build_stats_response(runs_dir, window_days: int) -> LLMUsageStatsResponse:
    daily_agg, runs_scanned = _get_daily_aggregates(runs_dir)
    today = datetime.now().astimezone().date()
    week_start = today - timedelta(days=today.weekday())  # Monday
    month_start = today.replace(day=1)
    window_start = today - timedelta(days=window_days - 1)

    daily_series: List[DailyUsage] = []
    for offset in range(window_days - 1, -1, -1):
        day = today - timedelta(days=offset)
        bucket = daily_agg.get(day.isoformat())
        totals = bucket["totals"] if bucket else _totals_dict()
        daily_series.append(DailyUsage(date=day.isoformat(), **totals))

    model_totals: Dict[tuple, Dict[str, int]] = {}
    for day, bucket in daily_agg.items():
        day_date = datetime.strptime(day, "%Y-%m-%d").date()
        if not (window_start <= day_date <= today):
            continue
        for (provider, model), totals in bucket["by_model"].items():
            target = model_totals.setdefault((provider, model), _totals_dict())
            _add_totals(target, totals)
    by_model = [
        ModelUsage(provider=provider, model=model, **totals)
        for (provider, model), totals in sorted(
            model_totals.items(), key=lambda kv: -kv[1]["total_tokens"]
        )
    ]

    return LLMUsageStatsResponse(
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        today=_range_totals(daily_agg, today, today),
        this_week=_range_totals(daily_agg, week_start, today),
        this_month=_range_totals(daily_agg, month_start, today),
        daily=daily_series,
        by_model=by_model,
        runs_scanned=runs_scanned,
        window_days=window_days,
    )


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_usage_routes(
    app: FastAPI,
    require_local_or_auth: Optional[Callable[..., Any]] = None,
) -> None:
    """Mount the usage stats routes onto ``app``."""
    host = _host()

    if require_local_or_auth is None:
        require_local_or_auth = host.require_local_or_auth

    @app.get(
        "/stats/llm-usage",
        response_model=LLMUsageStatsResponse,
        dependencies=[Depends(require_local_or_auth)],
    )
    async def get_llm_usage_stats(window_days: int = 14):
        """Day/week/month token usage aggregated from run artifacts."""
        window = max(1, min(int(window_days), 365))
        return _build_stats_response(host.RUNS_DIR, window)
