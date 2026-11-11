# ZCode Official MCP Bridge

本目录包含一个 stdio MCP 桥接器，让 TradingClaw 生产环境可以调用 ZCode 官方托管
的金融数据 MCP 网关（Wind 行情/公告/新闻、同花顺 iFinD 等），无需 ZCode 桌面
客户端参与请求链路。

## 原理

- 网关地址：`$ZCODE_BASE_URL/api/v1/mcp/server/<server_key>`（如
  `finance_wind_stock`、`finance_wind_docs`）。
- 鉴权需要 3 个 header：`Authorization`（ZCode JWT）、
  `Bigmodel-Target-Type: PERSONAL`、`X-Bigmodel-Authorization`（BigModel
  coding plan token）。
- 两个 token 都存放在 `~/.zcode/v2/credentials.json`（AES-256-GCM 加密，
  密钥派生方案与 ZCode 客户端一致，见 bridge 源码注释）。桥接器**每次调用**
  现读现解密，自动跟随 ZCode 客户端的 token 轮换；本文件与配置文件均不保存
  任何密钥。

## 配置（`~/.vibe-trading/agent.json`）

```json
{
  "mcp_servers": {
    "wind_stock": {
      "type": "stdio",
      "command": "<repo>/.venv/bin/python",
      "args": ["<repo>/agent/external_mcp/zcode_official_bridge.py"],
      "env": { "ZCODE_OFFICIAL_SERVER": "finance_wind_stock" },
      "tool_timeout": 60
    }
  }
}
```

同一脚本通过 `ZCODE_OFFICIAL_SERVER` 环境变量复用到任意官方 server key。

## 已验证的 server key

| key | 工具 |
| --- | --- |
| `finance_wind_stock` | 10 个：kline / quote / price_indicators / fundamentals / basicinfo / equity_holders / events / technicals / risk_metrics / search_stocks |
| `finance_wind_docs` | 2 个：get_company_announcements / get_financial_news |

`finance_hexin_stock`、`finance_hexin_index`、`finance_search` 同理可接。

## 前提与限制

1. 本机已登录 ZCode 桌面客户端（credentials.json 存在且有效），账号需为
   BigModel coding plan（网关校验 `code 3101`）。
2. 调用量与 ZCode 会话共享同一份 MCP 额度（当前 lite 档：1000 次/周期，
   可通过 `/api/v1/mcp/usage` 查询）。
3. ZCode 退出登录后桥接器会报 `credentials.json not found`，属预期失败。
4. 加密方案绑定 macOS 用户目录/用户名；换机或换用户需重新解密验证。
5. 不要把本桥接器输出的任何 header/token 写入日志或提交到仓库。

## Token 轮换后的恢复

症状：Wind 工具报 `gateway rejected credentials (HTTP 401/403)`。在本机仓库根目录执行：

```bash
bash scripts/sync_zcode_credentials.sh
```

脚本会同步最新凭证到服务器，并自动做一次真实 Wind 调用验证（无需重启服务）。
