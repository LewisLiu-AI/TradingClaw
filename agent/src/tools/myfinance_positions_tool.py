"""Read-only MyFinance positions tool: the user's live holdings.

The MyFinance App is where the user actually maintains their A-share
positions (shares, cost, notes). Any "我的持仓 / 仓位 / 账户盈亏" question
must be answered from this tool's live response — conversation memory may
hold positions that were sold or rebalanced long ago.

Config is shared with the MyFinance report-push channel: the
``channels.myfinance`` section (``base_url`` + ``apiToken``) in the
structured agent config. The backend middleware resolves the API token to
its owning user, so reads return exactly the holdings shown in the App.
Like the channel, requests target a same-host backend, so they bypass
proxy detection with ``trust_env=False``.

When the section (or just the token) is absent, ``check_available`` hides
the tool instead of registering something that can only fail.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from src.agent.tools import BaseTool
from src.channels.myfinance import MyFinanceConfig
from src.config.loader import load_agent_config

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100

# Response projection: the endpoints return the App's full rendering payload
# (technical snapshots, watchlist flags, …). The agent only needs the
# position economics, so every row is trimmed to these keys.
_POSITION_ITEM_FIELDS = (
    "symbol",
    "name",
    "industry_name",
    "market",
    "price",
    "prev_close",
    "change_amount",
    "change_pct",
    "quote_at",
    "shares",
    "cost_price",
    "cost_amount",
    "market_value",
    "profit",
    "profit_pct",
    "today_profit",
    "position_pct",
    "note",
)
_SUMMARY_FIELDS = (
    "count",
    "total_market_value",
    "total_cost",
    "total_profit",
    "total_profit_pct",
    "today_profit",
    "today_pct",
    "winners",
    "losers",
)
_TRADE_ITEM_FIELDS = (
    "symbol",
    "name",
    "side",
    "shares",
    "price",
    "amount",
    "realized_profit",
    "shares_after",
    "traded_at",
    "note",
)


def _load_config() -> MyFinanceConfig | None:
    """Read the current ``channels.myfinance`` section, or None when unset.

    Re-read on every call instead of caching at import: rotating the token in
    agent.json then takes effect without an agent restart.
    """
    raw = load_agent_config().channels.model_dump(mode="json", by_alias=False)
    section = raw.get("myfinance")
    if not isinstance(section, dict) or not section:
        return None
    try:
        config = MyFinanceConfig.model_validate(section)
    except ValueError:
        return None
    if not config.api_token:
        return None
    return config


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def _pick(source: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: source.get(field) for field in fields if field in source}


class MyFinancePositionsTool(BaseTool):
    """Fetch live positions / trade history from the user's MyFinance App."""

    name = "myfinance_positions"
    description = (
        "Read the user's REAL current stock holdings from their MyFinance App "
        "(shares, cost, market value, unrealized PnL, today PnL, position "
        "weights, plus quotes and totals). ALWAYS use this instead of "
        "remembered positions when the user asks about their own holdings, "
        "portfolio, or account PnL — memory may be stale. action='trades' "
        "returns the buy/sell history with realized PnL. Read-only."
    )
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["positions", "trades"],
                "description": "positions = current holdings snapshot (default); trades = buy/sell history.",
            },
            "page": {
                "type": "integer",
                "description": "Page number, trades only. Defaults to 1.",
            },
            "page_size": {
                "type": "integer",
                "description": f"Rows per page, trades only. Defaults to {_DEFAULT_PAGE_SIZE}, max {_MAX_PAGE_SIZE}.",
            },
        },
    }
    is_readonly = True
    # 持仓/成交是活数据，且单次调用很轻：允许同一次运行里重复调用。没有这个标记，
    # 迭代中后段的结果一旦被 microcompact 清成 [cleared]，模型想再取数会被
    # 重复调用拦截挡回（"already succeeded"），只能对着空结果瞎推断
    # ——2026-11-30 复盘会话里"三次调用全部返回空"就是这么来的。
    repeatable = True

    @classmethod
    def check_available(cls) -> bool:
        """Register only when the MyFinance section carries an API token."""
        return _load_config() is not None

    def execute(self, **kwargs: Any) -> str:
        """Call the MyFinance backend and return a slimmed JSON envelope.

        Args:
            **kwargs: ``action`` ("positions" | "trades", default "positions"),
                ``page`` / ``page_size`` for the trades listing.

        Returns:
            A JSON string ``{"ok": true, "source": "myfinance", "data": ...}``
            on success, or ``{"ok": false, "error": ...}`` on failure.
        """
        config = _load_config()
        if config is None:
            return _error(
                "MyFinance is not configured: set channels.myfinance.apiToken "
                "in the agent config"
            )

        action = kwargs.get("action") or "positions"
        if action not in ("positions", "trades"):
            return _error("action must be 'positions' or 'trades'")

        page = kwargs.get("page") or 1
        page_size = kwargs.get("page_size") or _DEFAULT_PAGE_SIZE
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            return _error("page must be a positive integer")
        if (
            not isinstance(page_size, int)
            or isinstance(page_size, bool)
            or page_size < 1
            or page_size > _MAX_PAGE_SIZE
        ):
            return _error(f"page_size must be an integer in 1..{_MAX_PAGE_SIZE}")

        # stocks 路由在后端挂载于 /api/v1/stocks 前缀下
        if action == "positions":
            path = "/stocks/positions"
            params: dict[str, Any] = {}
        else:
            path = "/stocks/positions/trades"
            params = {"page": page, "page_size": page_size}

        url = f"{config.base_url.rstrip('/')}{path}"
        try:
            # 同 execute 一样跑在 worker 线程里，同步客户端不会阻塞事件循环。
            # 目标是同机后端，trust_env=False 让 loopback 请求绕过代理判定
            # （与研报推送渠道同口径）。
            with httpx.Client(timeout=config.timeout_s, trust_env=False) as client:
                response = client.get(
                    url, headers={"X-API-Token": config.api_token}, params=params
                )
        except httpx.HTTPError as exc:
            return _error(f"MyFinance API unreachable: {exc}")

        if response.status_code in (401, 403):
            return _error(
                "MyFinance apiToken was rejected (invalid or expired); "
                "renew channels.myfinance.apiToken"
            )
        if response.status_code >= 300:
            return _error(
                f"MyFinance API returned {response.status_code}: "
                f"{response.text[:200]}"
            )

        try:
            payload = response.json()
        except ValueError:
            return _error("MyFinance API returned a non-JSON response")

        return json.dumps(
            {"ok": True, "source": "myfinance", "data": _project(action, payload)},
            ensure_ascii=False,
            default=str,
        )


def _project(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Trim the App-rendering payload down to position economics."""
    if action == "positions":
        data: dict[str, Any] = {
            "items": [
                _pick(item, _POSITION_ITEM_FIELDS) for item in payload.get("items", [])
            ],
            "summary": _pick(payload.get("summary") or {}, _SUMMARY_FIELDS),
            "has_positions": bool(payload.get("has_positions")),
        }
        if not data["has_positions"]:
            data["hint"] = "MyFinance reports no current holdings"
        updated_at = payload.get("updated_at")
        if updated_at:
            data["updated_at"] = updated_at
        return data
    return {
        "items": [_pick(item, _TRADE_ITEM_FIELDS) for item in payload.get("items", [])],
        "total": payload.get("total", 0),
        "realized_profit_total": payload.get("realized_profit_total"),
    }
