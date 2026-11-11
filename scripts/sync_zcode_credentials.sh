#!/usr/bin/env bash
# Sync local ZCode credentials to the production TradingClaw server so the
# wind_stock / wind_docs MCP bridges keep working after token rotation.
#
# Symptom when stale: Wind tools fail with
#   "gateway rejected credentials (HTTP 401/403)"
#
# Usage: bash scripts/sync_zcode_credentials.sh
# The bridge reads credentials.json on every call, so no service restart.
set -euo pipefail

REMOTE="${REMOTE:-vibe-prod}"                       # ssh host alias (~/.ssh/config)
REMOTE_CRED="${REMOTE_CRED:-/var/lib/vibe/.zcode/v2/credentials.json}"
REMOTE_BRIDGE="${REMOTE_BRIDGE:-/var/lib/vibe/external_mcp/zcode_official_bridge.py}"
REMOTE_PY="${REMOTE_PY:-/opt/vibe-trading/venv/bin/python}"
LOCAL_CRED="${HOME}/.zcode/v2/credentials.json"

[[ -f "$LOCAL_CRED" ]] || { echo "ERROR: $LOCAL_CRED not found — is ZCode desktop logged in?" >&2; exit 1; }

echo "==> syncing credentials.json -> $REMOTE:$REMOTE_CRED"
scp -q "$LOCAL_CRED" "$REMOTE:$REMOTE_CRED"
ssh "$REMOTE" "chown vibe:vibe '$REMOTE_CRED' && chmod 600 '$REMOTE_CRED'"

echo "==> verifying bridge end-to-end on $REMOTE (list_tools + real Wind call)"
ssh "$REMOTE" "ZCODE_CREDENTIALS_PATH='$REMOTE_CRED' \
ZCODE_CREDENTIAL_SECRET='zcode-credential-fallback:darwin:/Users/lewis:lewis' \
'$REMOTE_PY' - <<'PYEOF'
import asyncio, os
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

async def main():
    t = StdioTransport('$REMOTE_PY', ['$REMOTE_BRIDGE'],
                       env={**os.environ, 'ZCODE_OFFICIAL_SERVER': 'finance_wind_stock'})
    async with Client(t) as c:
        tools = await c.list_tools()
        print(f'  tools: {len(tools)} registered')
        res = await c.call_tool('get_stock_price_indicators',
                                {'windcode': '600519.SH', 'indexes': '最新成交价,涨跌幅'})
        print('  live call:', res.content[0].text[:120], '...')

asyncio.run(main())
PYEOF"

echo "==> OK: production Wind credentials are fresh (no restart needed)"
