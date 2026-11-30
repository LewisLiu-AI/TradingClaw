"""MyFinance 持仓工具的单元测试。

HTTP 全部打桩在 ``src.tools.myfinance_positions_tool.httpx.Client`` 上，
配置打桩在 ``load_agent_config`` 上，不触碰真实后端，也不读真实 agent.json。
"""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from src.config.schema import AgentConfig
from src.tools.myfinance_positions_tool import (
    MyFinancePositionsTool,
    _load_config,
)


def _config(**overrides):
    section = {"apiToken": "tok-123", **overrides}
    return AgentConfig.model_validate({"channels": {"myfinance": section}})


class _StubResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}
        self.text = "" if status_code < 300 else "boom"

    def json(self) -> dict:
        return self._payload


class _StubClient:
    """记录每次 GET 的 httpx.Client 替身。"""

    calls: list[tuple[str, dict, dict]] = []
    next_response = _StubResponse()
    next_exc: Exception | None = None

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs

    def __enter__(self) -> "_StubClient":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False

    def get(self, url: str, headers=None, params=None):
        _StubClient.calls.append((url, headers or {}, params or {}))
        if _StubClient.next_exc is not None:
            raise _StubClient.next_exc
        return _StubClient.next_response


@pytest.fixture()
def stub_httpx(monkeypatch: pytest.MonkeyPatch):
    _StubClient.calls = []
    _StubClient.next_response = _StubResponse()
    _StubClient.next_exc = None
    monkeypatch.setattr(
        "src.tools.myfinance_positions_tool.httpx.Client", _StubClient
    )
    return _StubClient


@pytest.fixture()
def configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "src.tools.myfinance_positions_tool.load_agent_config", lambda: _config()
    )


class TestConfigGating:
    """token 缺失时工具不注册，配置齐全时能解析出渠道同款配置。"""

    def test_unavailable_without_myfinance_section(self, monkeypatch):
        monkeypatch.setattr(
            "src.tools.myfinance_positions_tool.load_agent_config",
            lambda: AgentConfig(),
        )
        assert MyFinancePositionsTool.check_available() is False

    def test_unavailable_with_empty_token(self, monkeypatch):
        monkeypatch.setattr(
            "src.tools.myfinance_positions_tool.load_agent_config",
            lambda: _config(apiToken=""),
        )
        assert MyFinancePositionsTool.check_available() is False

    def test_available_with_token(self, monkeypatch):
        monkeypatch.setattr(
            "src.tools.myfinance_positions_tool.load_agent_config",
            lambda: _config(),
        )
        assert MyFinancePositionsTool.check_available() is True

    def test_load_config_resolves_channel_aliases(self, monkeypatch):
        monkeypatch.setattr(
            "src.tools.myfinance_positions_tool.load_agent_config",
            lambda: _config(baseUrl="http://127.0.0.1:18889/api/v1"),
        )
        config = _load_config()
        assert config is not None
        assert config.api_token == "tok-123"
        assert config.base_url == "http://127.0.0.1:18889/api/v1"


class TestRepeatable:
    """持仓/成交是活数据：必须允许同一次运行里重复调用。

    回归背景（2026-11-30）：工具默认 repeatable=False，长会话里 iter 1 的结果被
    microcompact 清成 [cleared] 后，模型补取数据被重复调用拦截挡回，最终在复盘
    里误报"三次调用全部返回空"。活数据工具必须标记 repeatable=True。
    """

    def test_tool_is_repeatable(self):
        assert MyFinancePositionsTool.repeatable is True

    def test_is_readonly(self):
        assert MyFinancePositionsTool.is_readonly is True


class TestValidation:
    """参数与配置校验失败时返回 ok=false 的 envelope。"""

    def test_not_configured(self, monkeypatch, stub_httpx):
        monkeypatch.setattr(
            "src.tools.myfinance_positions_tool.load_agent_config",
            lambda: AgentConfig(),
        )
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is False
        assert "not configured" in payload["error"]

    def test_invalid_action(self, configured, stub_httpx):
        payload = json.loads(MyFinancePositionsTool().execute(action="notes"))
        assert payload["ok"] is False
        assert "action" in payload["error"]

    def test_invalid_page_size(self, configured, stub_httpx):
        payload = json.loads(MyFinancePositionsTool().execute(action="trades", page_size=500))
        assert payload["ok"] is False
        assert "page_size" in payload["error"]


class TestPositions:
    """持仓快照：瘦身投影、汇总、空持仓提示。"""

    _PAYLOAD = {
        "items": [
            {
                "stock_id": 1,
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "industry_name": "白酒",
                "market": "A",
                "price": "1500.00",
                "prev_close": "1480.00",
                "change_amount": "20.00",
                "change_pct": 1.35,
                "quote_at": "2026-11-27T15:00:00",
                "watchlist_enabled": 1,
                "shares": "100",
                "cost_price": "1400.00",
                "cost_amount": "140000.00",
                "market_value": "150000.00",
                "profit": "10000.00",
                "profit_pct": 7.14,
                "today_profit": "2000.00",
                "position_pct": 62.5,
                "note": "长期持有",
                "technical": {"tech_score": 80, "trend": "up"},
            }
        ],
        "summary": {
            "count": 1,
            "total_market_value": "150000.00",
            "total_cost": "140000.00",
            "total_profit": "10000.00",
            "total_profit_pct": 7.14,
            "today_profit": "2000.00",
            "today_pct": 1.35,
            "winners": 1,
            "losers": 0,
        },
        "has_positions": True,
        "has_watchlist": True,
        "updated_at": "2026-11-27T15:00:01",
    }

    def test_projects_slim_items_and_summary(self, configured, stub_httpx):
        _StubClient.next_response = _StubResponse(payload=self._PAYLOAD)
        payload = json.loads(MyFinancePositionsTool().execute())

        assert payload["ok"] is True
        assert payload["source"] == "myfinance"

        (url, headers, _params), = _StubClient.calls
        assert url == "http://127.0.0.1:18889/api/v1/stocks/positions"
        assert headers == {"X-API-Token": "tok-123"}

        data = payload["data"]
        assert data["has_positions"] is True
        assert data["updated_at"] == "2026-11-27T15:00:01"

        (row,) = data["items"]
        assert row["symbol"] == "600519.SH"
        assert row["market_value"] == "150000.00"
        assert row["position_pct"] == 62.5
        # App 渲染用的大字段不进 agent 上下文
        assert "technical" not in row
        assert "stock_id" not in row
        assert "watchlist_enabled" not in row

        assert data["summary"]["count"] == 1
        assert data["summary"]["total_profit"] == "10000.00"
        assert "has_watchlist" not in data

    def test_empty_holdings_hint(self, configured, stub_httpx):
        _StubClient.next_response = _StubResponse(
            payload={"items": [], "summary": {}, "has_positions": False}
        )
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is True
        assert payload["data"]["has_positions"] is False
        assert "no current holdings" in payload["data"]["hint"]


class TestTrades:
    """交易流水：分页参数、流水投影、累计已实现盈亏。"""

    _PAYLOAD = {
        "items": [
            {
                "id": 9,
                "stock_id": 1,
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "side": "buy",
                "shares": "100",
                "price": "1400.00",
                "amount": "140000.00",
                "cost_price": None,
                "realized_profit": None,
                "shares_after": "100",
                "traded_at": "2026-11-20T10:00:00",
                "note": None,
            }
        ],
        "total": 1,
        "realized_profit_total": "3200.50",
    }

    def test_projects_trades_with_paging(self, configured, stub_httpx):
        _StubClient.next_response = _StubResponse(payload=self._PAYLOAD)
        payload = json.loads(
            MyFinancePositionsTool().execute(action="trades", page=2, page_size=50)
        )

        assert payload["ok"] is True
        (_url, _headers, params), = _StubClient.calls
        assert params == {"page": 2, "page_size": 50}

        data = payload["data"]
        assert data["total"] == 1
        assert data["realized_profit_total"] == "3200.50"

        (row,) = data["items"]
        assert row["symbol"] == "600519.SH"
        assert row["side"] == "buy"
        assert row["traded_at"] == "2026-11-20T10:00:00"
        assert "stock_id" not in row
        assert "id" not in row


class TestErrors:
    """后端不可用/鉴权失败时给出可操作的错误信息。"""

    def test_token_rejected(self, configured, stub_httpx):
        _StubClient.next_response = _StubResponse(status_code=401, payload={})
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is False
        assert "apiToken" in payload["error"]

    def test_server_error_includes_status(self, configured, stub_httpx):
        _StubClient.next_response = _StubResponse(status_code=500, payload={})
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is False
        assert "500" in payload["error"]

    def test_connection_error(self, configured, stub_httpx):
        _StubClient.next_exc = httpx.ConnectError("connection refused")
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is False
        assert "unreachable" in payload["error"]

    def test_non_json_response(self, configured, stub_httpx):
        response = _StubResponse(payload={})
        response.json = lambda: (_ for _ in ()).throw(ValueError("not json"))
        _StubClient.next_response = response
        payload = json.loads(MyFinancePositionsTool().execute())
        assert payload["ok"] is False
        assert "non-JSON" in payload["error"]
