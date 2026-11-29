"""Regression tests for the LLM usage stats endpoint."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api_server
from src.api import usage_routes


def _write_usage(
    runs_dir: Path,
    run_id: str,
    totals: dict[str, int],
    provider: str = "deepseek",
    model: str = "deepseek-v4-flash",
    mtime: datetime | date | None = None,
    raw: str | None = None,
) -> None:
    run_path = runs_dir / run_id
    run_path.mkdir(parents=True, exist_ok=True)
    payload = raw if raw is not None else json.dumps(
        {
            "provider": provider,
            "model": model,
            "totals": totals,
            "per_iteration": [],
            "updated_at": "2026-01-01T00:00:00Z",
        }
    )
    artifact = run_path / "llm_usage.json"
    artifact.write_text(payload, encoding="utf-8")
    if mtime is not None:
        # date 归一到当天中午, 避开时区/日边界
        if not isinstance(mtime, datetime):
            mtime = datetime.combine(mtime, datetime.min.time()).replace(hour=12)
        stamp = mtime.timestamp()
        os.utime(artifact, (stamp, stamp))


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(api_server, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.delenv("API_AUTH_KEY", raising=False)
    # 用例之间必须失效模块级 TTL 缓存
    usage_routes._scan_cache["expires"] = 0.0
    return TestClient(api_server.app, client=("127.0.0.1", 50000))


def test_usage_stats_aggregates_day_week_month(
    client: TestClient, tmp_path: Path
) -> None:
    runs_dir = tmp_path / "runs"
    now = datetime.now().astimezone()
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    last_month_day = today.replace(day=1) - timedelta(days=1)  # 必然在上个月
    stale_day = today - timedelta(days=400)  # 窗口外

    _write_usage(runs_dir, "run-a", {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110, "calls": 2}, mtime=now)
    _write_usage(
        runs_dir, "run-b", {"input_tokens": 30, "output_tokens": 5, "total_tokens": 35, "calls": 1},
        provider="workbuddy", model="deepseek-v4.1-flash", mtime=now,
    )
    _write_usage(runs_dir, "run-c", {"input_tokens": 500, "output_tokens": 50, "total_tokens": 550, "calls": 3}, mtime=last_month_day)
    _write_usage(runs_dir, "run-d", {"input_tokens": 999, "output_tokens": 99, "total_tokens": 1098, "calls": 9}, mtime=stale_day)
    _write_usage(runs_dir, "run-e", None, raw="not json", mtime=now)

    response = client.get("/stats/llm-usage")

    assert response.status_code == 200
    body = response.json()

    # 今日 = run-a + run-b (run-e 损坏跳过)
    assert body["today"]["input_tokens"] == 130
    assert body["today"]["total_tokens"] == 145
    assert body["today"]["calls"] == 3

    # 本周 = 本周历日的全部聚合(动态计算, 含今日; run-c 在上个月, 仅当
    # 本周一起点落在上个月且 run-c ≥ 周一时才计入 — 用同款日期逻辑求期望)
    expected_week_input = 130
    expected_week_calls = 3
    day_cursor = week_start
    while day_cursor <= today:
        if day_cursor == today:
            expected_week_input += 0
        if last_month_day >= week_start and day_cursor == last_month_day:
            expected_week_input += 500
            expected_week_calls += 3
        day_cursor += timedelta(days=1)
    assert body["this_week"]["input_tokens"] == expected_week_input
    assert body["this_week"]["calls"] == expected_week_calls

    # 本月 = 本月历日(至少含今日; run-c 上个月不计)
    assert body["this_month"]["input_tokens"] == 130

    # 逐日序列: 默认 14 天, 今日槽位等于今日聚合
    assert len(body["daily"]) == 14
    assert body["daily"][-1]["date"] == today.isoformat()
    assert body["daily"][-1]["input_tokens"] == 130
    assert body["daily"][0]["input_tokens"] == 0

    # by_model 仅统计窗口内(默认14天): run-c(上个月)与 run-d(400天前)不出现,
    # 按 total_tokens 降序
    assert [(m["provider"], m["model"]) for m in body["by_model"]] == [
        ("deepseek", "deepseek-v4-flash"),
        ("workbuddy", "deepseek-v4.1-flash"),
    ]
    assert body["by_model"][0]["input_tokens"] == 100
    assert body["runs_scanned"] == 4


def test_usage_stats_window_days_clamped(client: TestClient) -> None:
    response = client.get("/stats/llm-usage", params={"window_days": 9999})

    assert response.status_code == 200
    assert response.json()["window_days"] == 365


def test_usage_stats_missing_runs_dir(client: TestClient, tmp_path: Path) -> None:
    # RUNS_DIR 指向不存在目录时返回全零而非 500
    response = client.get("/stats/llm-usage")

    assert response.status_code == 200
    body = response.json()
    assert body["today"]["total_tokens"] == 0
    assert body["runs_scanned"] == 0


def test_usage_stats_cache_respects_ttl(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs_dir = tmp_path / "runs"
    now = datetime.now().astimezone()
    _write_usage(runs_dir, "run-a", {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11, "calls": 1}, mtime=now)

    first = client.get("/stats/llm-usage").json()
    assert first["today"]["input_tokens"] == 10

    # TTL 内追加 run: 缓存生效, 读不到新数据
    _write_usage(runs_dir, "run-b", {"input_tokens": 20, "output_tokens": 2, "total_tokens": 22, "calls": 1}, mtime=now)
    cached = client.get("/stats/llm-usage").json()
    assert cached["today"]["input_tokens"] == 10

    # 缓存过期后重新扫描
    monkeypatch.setattr(usage_routes, "_scan_cache", {"expires": 0.0, "daily": {}, "runs_scanned": 0})
    fresh = client.get("/stats/llm-usage").json()
    assert fresh["today"]["input_tokens"] == 30
