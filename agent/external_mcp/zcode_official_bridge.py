#!/usr/bin/env python3
"""ZCode official MCP bridge: expose ZCode-hosted official MCP servers locally.

Bridges ZCode-hosted official MCP gateways (``finance_wind_stock``,
``finance_wind_docs``, ...) to a local stdio MCP server, so TradingClaw can
consume them in production without the ZCode desktop client in the loop.

Auth model (mirrors the ZCode client, verified against the live gateway):

- Credentials live in ``~/.zcode/v2/credentials.json`` and are encrypted at
  rest (``enc:v1:{iv}.{tag}.{ciphertext}``, base64url, AES-256-GCM keyed by
  ``sha256(secret)``). Secret is ``$ZCODE_CREDENTIAL_SECRET`` when set,
  otherwise the client's deterministic fallback string.
- The gateway expects exactly three headers per request:
  ``Authorization: Bearer <zcodejwttoken>``,
  ``Bigmodel-Target-Type: PERSONAL`` and
  ``X-Bigmodel-Authorization: Bearer <bigmodel access_token>``.
- Headers are rebuilt from disk on every call, so rotation performed by the
  ZCode app is picked up automatically. Nothing secret is stored here or
  logged.

Env:
    ZCODE_OFFICIAL_SERVER   gateway server key (default ``finance_wind_stock``)
    ZCODE_BASE_URL          gateway origin (default ``https://zcode.z.ai``)
    ZCODE_CREDENTIALS_PATH  credential store override (default
                            ``~/.zcode/v2/credentials.json``)

Caveats: requires the user to be logged into the ZCode desktop app on this
machine; calls share the coding-plan MCP quota; JSON-RPC errors (quota,
plan) surface as MCP tool errors verbatim.
"""

from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import json
import logging
import os
import sys
from itertools import count
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from mcp import types as mcp_types
from mcp.server.lowlevel import Server
from mcp.server.models import InitializationOptions
from mcp.types import ServerCapabilities

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("zcode-official-bridge")

CREDENTIALS_PATH = Path(
    os.environ.get("ZCODE_CREDENTIALS_PATH") or Path.home() / ".zcode" / "v2" / "credentials.json"
)
BASE_URL = (os.environ.get("ZCODE_BASE_URL") or "https://zcode.z.ai").rstrip("/")
SERVER_KEY = os.environ.get("ZCODE_OFFICIAL_SERVER") or "finance_wind_stock"
GATEWAY_URL = f"{BASE_URL}/api/v1/mcp/server/{SERVER_KEY}"
REQUEST_TIMEOUT = float(os.environ.get("ZCODE_OFFICIAL_TIMEOUT", "60"))

_ENC_PREFIX = "enc:v1:"
_REQUEST_ID = count(1)


class BridgeError(RuntimeError):
    """Fatal bridge-side failure surfaced to the MCP client."""


def _credential_secret() -> str:
    """Derive the credential-encryption secret exactly like the ZCode client."""
    env_secret = (os.environ.get("ZCODE_CREDENTIAL_SECRET") or "").strip()
    if env_secret:
        return env_secret
    return f"zcode-credential-fallback:{sys.platform}:{Path.home()}:{getpass.getuser()}"


def _b64url_decode(data: str) -> bytes:
    """base64url decode tolerating stripped padding (Node Buffer behavior)."""
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _decrypt(value: str) -> str:
    """Decrypt one ``enc:v1`` credential entry; plaintext passes through."""
    if not value.startswith(_ENC_PREFIX):
        return value
    try:
        iv_b64, tag_b64, ct_b64 = value[len(_ENC_PREFIX) :].split(".")
        key = hashlib.sha256(_credential_secret().encode()).digest()
        iv = _b64url_decode(iv_b64)
        tag = _b64url_decode(tag_b64)
        ct = _b64url_decode(ct_b64)
        # AESGCM expects ciphertext and tag concatenated.
        plain = AESGCM(key).decrypt(iv, ct + tag, None)
        return plain.decode("utf-8")
    except Exception as exc:  # noqa: BLE001 - decrypt failures are config issues
        raise BridgeError(
            f"credential decrypt failed: {exc}. "
            "Is this the same user/machine that encrypted ZCode credentials?"
        ) from exc


def _load_gateway_headers() -> dict[str, str]:
    """Build the three official-MCP headers from the on-disk credential store."""
    try:
        raw = json.loads(CREDENTIALS_PATH.read_text())
    except FileNotFoundError as exc:
        raise BridgeError(
            f"{CREDENTIALS_PATH} not found: log into the ZCode desktop app first"
        ) from exc
    except json.JSONDecodeError as exc:
        raise BridgeError(f"{CREDENTIALS_PATH} is not valid JSON: {exc}") from exc

    zcode_jwt = _decrypt(raw.get("zcodejwttoken", ""))
    bigmodel_token = _decrypt(raw.get("oauth:bigmodel:access_token", ""))
    if not zcode_jwt or not bigmodel_token:
        raise BridgeError(
            "credentials.json is missing zcodejwttoken / oauth:bigmodel:access_token; "
            "log into the ZCode desktop app with a coding plan"
        )
    return {
        "Authorization": f"Bearer {zcode_jwt}",
        "Bigmodel-Target-Type": "PERSONAL",
        "X-Bigmodel-Authorization": f"Bearer {bigmodel_token}",
    }


def _extract_sse_data(text: str) -> dict[str, Any] | None:
    """Return the last JSON-RPC payload from an SSE body, if any."""
    for line in reversed(text.splitlines()):
        if line.startswith("data:"):
            payload = line[len("data:") :].strip()
            if payload:
                return json.loads(payload)
    return None


async def _rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """One JSON-RPC round trip to the gateway, raising on JSON-RPC errors."""
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": next(_REQUEST_ID), "method": method}
    if params is not None:
        payload["params"] = params
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **_load_gateway_headers(),
    }
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        resp = await client.post(GATEWAY_URL, json=payload, headers=headers)
    if resp.status_code in (401, 403):
        raise BridgeError(f"gateway rejected credentials (HTTP {resp.status_code}); re-login ZCode")
    resp.raise_for_status()

    content_type = resp.headers.get("content-type", "")
    body = _extract_sse_data(resp.text) if "text/event-stream" in content_type else None
    if body is None:
        body = resp.json()
    if isinstance(body, dict) and body.get("error"):
        err = body["error"]
        code, message = err.get("code"), err.get("message")
        raise RuntimeError(f"gateway JSON-RPC error {code}: {message}")
    return body.get("result", {})


_upstream_tools: list[mcp_types.Tool] | None = None


async def _list_upstream_tools(force_refresh: bool = False) -> list[mcp_types.Tool]:
    """Fetch and cache the upstream tool catalog."""
    global _upstream_tools
    if _upstream_tools is not None and not force_refresh:
        return _upstream_tools
    result = await _rpc("tools/list")
    _upstream_tools = [
        mcp_types.Tool(
            name=item["name"],
            description=item.get("description") or "",
            inputSchema=item.get("inputSchema") or {"type": "object", "properties": {}},
        )
        for item in result.get("tools", [])
    ]
    logger.info("upstream %s exposes %d tools", SERVER_KEY, len(_upstream_tools))
    return _upstream_tools


app = Server("zcode-official-bridge")


@app.list_tools()
async def _list_tools() -> list[mcp_types.Tool]:
    return await _list_upstream_tools()


@app.call_tool()
async def _call_tool(
    name: str, arguments: dict[str, Any] | None
) -> list[mcp_types.TextContent]:
    try:
        result = await _rpc("tools/call", {"name": name, "arguments": arguments or {}})
    except RuntimeError as exc:
        message = str(exc)
        if "Unknown tool" in message or "-32602" in message or "-32601" in message:
            # Upstream catalog moved on; refresh once and retry.
            await _list_upstream_tools(force_refresh=True)
            result = await _rpc("tools/call", {"name": name, "arguments": arguments or {}})
        else:
            raise
    blocks = []
    for item in result.get("content", []):
        if item.get("type") == "text":
            blocks.append(mcp_types.TextContent(type="text", text=item.get("text", "")))
    if not blocks:
        blocks.append(mcp_types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False)))
    return blocks


async def _amain() -> None:
    from mcp.server.stdio import stdio_server

    async with stdio_server() as (read_stream, write_stream):
        await app.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="zcode-official-bridge",
                server_version="0.1.0",
                capabilities=ServerCapabilities(tools={"listChanged": False}),
            ),
        )


if __name__ == "__main__":
    logger.info("bridging %s -> %s", SERVER_KEY, GATEWAY_URL)
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass
