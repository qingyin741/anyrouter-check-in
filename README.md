# Any Router 多账号自动签到

[![GitHub Actions](https://github.com/millylee/anyrouter-check-in/workflows/PR%20Quality%20Checks/badge.svg)](https://github.com/millylee/anyrouter-check-in/actions)
[![codecov](https://codecov.io/gh/millylee/anyrouter-check-in/branch/main/graph/badge.svg)](https://codecov.io/gh/millylee/anyrouter-check-in)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/millylee/anyrouter-check-in/main.svg)](https://results.pre-commit.ci/latest/github/millylee/anyrouter-check-in/main)
[![Python Version](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/github/license/millylee/anyrouter-check-in)](LICENSE)

多平台、多账号自动签到，内置 AnyRouter 与 AgentRouter，也支持配置兼容的 New API / One API 服务商。

## 新版 AnyRouter 认证

新版网页使用 **刷新 Cookie → 短期 Bearer → 查询状态 → 签到** 的流程。本次适配依据登录后的 `/profile` 页面实际请求：

1. `POST /api/user/auth/refresh`：使用 `new_api_refresh` 获取 `data.access_token`。
2. `GET /api/user/self`：携带 `Authorization: Bearer ...` 验证账号。
3. `GET /api/user/checkin?month=YYYY-MM`：确认今日签到状态。
4. 仅在今日未签到时，提交一次 `POST /api/user/checkin`。提交结果不明确时只重新查询状态，不重复提交。

`new_api_refresh` 是 **HttpOnly** Cookie，Path 为 **`/api/user/auth`**，因此 `document.cookie` 和签到请求的 Cookie 请求头里可能都看不到它。请在开发者工具 **Application / 存储 → Cookies → https://anyrouter.top** 查看。`new_api_has_session` 只是页面登录标记，单独复制它不能认证。新版默认流程无需旧的 `session` 和 `api_user`，也无需寻找 PAT 入口。

脚本不会保存短期 Bearer；刷新 Cookie 轮换后会立即更新本地状态，即使后续签到失败也会保留新值。通知奖励采用服务端签到结果，不把余额变化直接当作签到奖励。

## 使用方法

### 1. Fork 仓库并配置账号

Fork 本仓库，然后在 **Settings → Environments** 创建名为 `production` 的环境，添加 Secret **`ANYROUTER_ACCOUNTS`**，值为 JSON 数组。

**方式一：导入新版刷新 Cookie**（适用于已有网页登录态，包括第三方登录账号）：

```json
[
  {
    "name": "AnyRouter 主账号",
    "provider": "anyrouter",
    "auth_mode": "refresh",
    "cookies": {
      "new_api_refresh": "复制 Application 中的完整值"
    }
  }
]
```

登录 AnyRouter 后，从 Application / 存储面板复制 `new_api_refresh` 的完整值。不要只复制 `new_api_has_session`。WAF Cookie 缺失时，脚本会启动 CloakBrowser 获取；也支持在 `cookies` 中提供 Cookie 字典或完整 Cookie 字符串。

**方式二：邮箱密码浏览器登录**（仅适用于支持本站邮箱密码登录的账号）：

```json
[
  {
    "name": "邮箱账号",
    "email": "account@example.com",
    "password": "你的登录密码"
  }
]
```

脚本监听浏览器的认证响应，读取网页获得的 Bearer，并通过 `/api/user/self` 验证用户。浏览器 Profile 会保存在 `.browser_profiles`。第三方登录、验证码或其他交互要求可能仍需人工重新登录，此时可以使用方式一。

### 2. 配置跨运行登录状态保存

**GitHub Actions 使用刷新 Cookie 时，请同时配置 Secret `CHECKIN_STATE_KEY`**。服务端可能轮换刷新 Cookie；只反复使用最初的 Secret，后续任务可能失效。

在本地项目目录生成一次密钥：

```bash
uv sync --frozen
uv run python scripts/session_state.py keygen
```

将输出的完整密钥保存为 `production` 环境的 Secret **`CHECKIN_STATE_KEY`**，不要放进账号 JSON。Actions 使用此密钥加密 `.auth_state` 和 `.browser_profiles`，仅缓存加密文件 `.checkin-state.enc`。每次运行会保存新缓存，并且串行运行，避免同时轮换同一凭据。

- 没有配置密钥时，不会跨 Actions 运行保存登录状态。邮箱密码账号会重新登录；仅导入 Cookie 的账号可能在下一次任务失效。
- 更换密钥前，在 Actions → Caches 删除 `login-state-v2-` 开头的旧缓存，再导入有效的登录凭据。
- 旧版本缓存的 `browser-profiles-` 是明文浏览器登录状态，新版不再读取。升级后请在 Actions → Caches 删除这些旧缓存。
- GitHub Cache 被清理或过期后，原始刷新 Cookie 可能已不可用，需要重新登录更新账号 Secret。加密缓存不能保证永久免登录。

本地运行会自动将轮换后的刷新 Cookie 保存在 `.auth_state`，文件权限为 `0600`。可用 `CHECKIN_AUTH_STATE_DIR` 指定目录；该目录不要提交或共享。更换账号配置中的 Cookie 会使用新的状态文件。不要在浏览器与多个自动化环境中同时使用同一份刷新凭据。

### 3. 启用并测试 Actions

在仓库的 **Actions → AnyRouter 自动签到** 中启用 workflow，然后点击 **Run workflow** 手动测试。默认每六小时运行一次，实际调度时间由 GitHub 决定。

日志会显示认证和签到结果，不输出 Bearer 或刷新 Cookie。`DEBUG_MODE` 仅用于排错；开启后会上传可能包含账号页面的截图。部分账号失败时，现有行为仍为只要有账号成功就返回成功，请同时查看每个账号的日志或通知。

## 账号配置字段

| 字段 | 作用 |
| --- | --- |
| `name` | 可选显示名称，默认 `Account 1` 等 |
| `provider` | 默认 `anyrouter`；内置 `agentrouter` |
| `cookies` | Cookie 字典或 `name=value; name2=value2` 字符串 |
| `auth_mode` | `auto`（默认）、`refresh` 或 `session` |
| `email` / `password` | 浏览器邮箱密码登录 |
| `token` | 显式 Bearer，仅供确实支持用户管理接口访问令牌的部署使用 |
| `api_user` | 旧版 session 认证使用的用户标识；新版刷新认证无需填写 |

认证优先级为 `token` → 邮箱密码 → Cookie。`auto` 在内置 AnyRouter 存在 `new_api_refresh` 时使用刷新认证；`refresh` 强制使用服务商的刷新接口；`session` 强制使用旧会话方式。认证失败会停止该账号的签到，不会用旧 Cookie 自动回退。

### PAT / 访问令牌说明

PAT 是个人访问令牌，与网页的短期 `access_token`、`new_api_refresh` 以及调用模型的 API Key 不同。只有站点实际提供个人访问令牌功能、且该令牌允许访问用户及签到接口时，才使用 `token` 配置。本项目不假定新版 AnyRouter 存在 PAT 创建入口，也不要求你生成 PAT。模型调用的 `sk-...` Key 不能直接当作网页登录凭据。

### 旧版 session 与其他服务商

仍支持旧站的 session 认证，显式指定 `auth_mode: "session"`：

```json
[
  {
    "name": "旧版站点",
    "provider": "agentrouter",
    "auth_mode": "session",
    "cookies": {"session": "旧站会话值"},
    "api_user": "你的用户标识"
  }
]
```

这里的 `session` 示例用于仍采用该认证方式的站点。新版 AnyRouter 请使用前面的刷新 Cookie 配置。

## 自定义 Provider 配置（可选）

`anyrouter`、`agentrouter` 已内置。通过环境变量或 `production` 环境 Secret **`PROVIDERS`** 可添加服务商或覆盖内置配置：

```json
{
  "customrouter": {
    "domain": "https://custom.example.com",
    "login_path": "/login",
    "console_path": "/profile",
    "refresh_path": "/api/user/auth/refresh",
    "sign_in_path": "/api/user/checkin",
    "user_info_path": "/api/user/self"
  }
}
```

| 字段 | 默认值 / 用途 |
| --- | --- |
| `domain` | 必填，站点地址 |
| `login_path` | `/login`，浏览器登录页面 |
| `console_path` | 自定义站点默认 `/console`；内置 AnyRouter 为 `/profile`，登录后验证页面 |
| `refresh_path` | 自定义站点默认 `null`；内置 AnyRouter 为 `/api/user/auth/refresh` |
| `sign_in_path` | 自定义站点默认 `/api/user/sign_in`；内置 AnyRouter 为 `/api/user/checkin`；`null` 表示访问用户信息时自动签到 |
| `user_info_path` | `/api/user/self` |
| `api_user_key` | `new-api-user`，旧会话用户标识请求头 |
| `bypass_method` | 默认 `null`；`waf_cookies` 启用浏览器获取 WAF Cookie |
| `waf_cookie_names` | 启用 WAF 时所需的 Cookie 名称列表 |
| `use_proxy` | 是否使用代理；内置 AnyRouter 为 `false`、AgentRouter 为 `true` |
| `persist_profile` | 是否保留浏览器登录 Profile；内置 AnyRouter 为 `true` |

内置配置的覆盖会继承未指定的字段；全新服务商使用表格中的默认值。自定义新版站点使用刷新认证时，请同时设置 `refresh_path` 和账号的 `auth_mode: "refresh"`。`refresh_path` 适配与 AnyRouter 相同的 Cookie 名称和 JSON 响应协议。`sign_in_path: "/api/user/checkin"` 会启用 New API 签到状态预检。

## 代理配置（可选）

内置的 `agentrouter` 默认 `use_proxy: true`。如果你的运行环境访问该平台不稳定，可以在 GitHub Actions 中配置代理。

在仓库 Settings -> Environments -> production -> Environment secrets 中添加下面**任意一个**：

- `SOFTETHER_VPN_CONFIG`：SoftEther 软件导出的 `.vpn` 文件**完整原文**，保留换行。自动导入连接，建立 VPN，并提供本地 HTTP 代理入口。
- `PROXY_SUBSCRIPTION_URL`：Clash/Mihomo 订阅链接。设置后 workflow 会启动 mihomo 拉取订阅。
- `PROXY_SHARE_LINKS`：直接填写节点分享链接，**一行一个**，可以填多个。设置后 workflow 会启动 sing-box，把所有节点放进一个自动测速分组（`urltest`），由 sing-box 自己选出可用节点。

优先级从高到低为 **`SOFTETHER_VPN_CONFIG` → `PROXY_SUBSCRIPTION_URL` → `PROXY_SHARE_LINKS` → 已有 `CHECKIN_PROXY_URL` → 直连**。选择第一个非空配置，每次只启动一个后端；选中的后端失败后不会逐级尝试其他方式。清空高优先级 Secret 后，下次运行才会选择后面的方式。

### SoftEther VPN：粘贴 `.vpn` 即可接入

1. 在 SoftEther VPN Client Manager 中导出需要的连接；如果询问是否删除用户名和密码，选择**保留认证信息**。
2. 用文本编辑器打开 `.vpn`，复制文件全部内容到 `production` 环境的 Secret **`SOFTETHER_VPN_CONFIG`**。不要额外加引号、代码块，也不要转换成 JSON/Base64。
3. 手动运行 Actions。脚本自动下载并校验固定版本 SoftEther `v4.44-9807-rtm`，导入连接、适配 Linux 虚拟网卡、获取 DHCP/DNS，最后检测代理请求是否成功。

只新增这一个必填 Secret。支持 Windows 导出的 UTF-8 BOM 和 CRLF；服务器、Hub、认证材料和证书校验设置交给 SoftEther 原生导入。GitHub 单个 Secret 上限为 48 KB。导出时移除密码、使用智能卡/交互认证，或依赖导出文件以外的本机证书材料，都不能仅靠这一个 Secret 自动连接。

第一版支持 **Linux x86_64（当前 Ubuntu Actions runner）**，需要 root 或免密 sudo、`/dev/net/tun`，并通过 apt 安装缺失的编译及网络工具。VPN 服务端需要提供 **IPv4 DHCP（地址、掩码、网关、DNS）和可用的目标网络出口**；仅有 Windows 网卡静态 IP 配置的连接不适用。`.vpn` 中指定的上游代理也必须能从 runner 访问。

SoftEther 客户端使用宿主网络建立隧道；HTTP 代理和 DHCP 在独立网络命名空间中运行，其唯一网络出口通过虚拟网卡通往 VPN。DNS 使用 VPN 的 DHCP 配置，该空间关闭 IPv6。宿主机的默认路由、DNS 和防火墙不作修改。VPN 断开后，已发布的代理入口请求会失败，不会绕过 VPN 直连。

沿用 `PROXY_PORT`（默认 `7890`）、`PROXY_TEST_URL` 和 `PROXY_REQUIRED`。SoftEther 准备失败时，`PROXY_REQUIRED=true` 使任务失败；默认 `false` 会清理后继续签到，并清空后续 Actions 步骤的代理地址。不会自动尝试较低优先级配置。日志不输出 `.vpn` 内容或原生客户端的敏感诊断；导入后删除临时 `.vpn`，客户端运行配置保存在仅 root 可访问的目录中。异常退出会清理运行目录，任务结束时 `stop_proxy.sh` 关闭全部进程并删除本次创建的网络资源。

本地 Linux 使用时，先将变量导出到 shell（只写进 `.env` 不会自动启动 VPN），再执行：

```bash
export SOFTETHER_VPN_CONFIG="$(cat /path/to/connection.vpn)"
if PROXY_REQUIRED=true bash scripts/setup_proxy.sh; then
  CHECKIN_PROXY_URL=http://127.0.0.1:7890 uv run checkin.py
fi
bash scripts/stop_proxy.sh
```

示例仅在准备成功后启动签到。支持的是单个导出连接；运行环境已有 SoftEther 客户端占用管理端口 `9930` 时会拒绝启动，避免干扰现有连接。

### 分享链接与已有代理

`PROXY_SHARE_LINKS` 支持两类写法：

- **隧道协议分享链接**：`vless://`、`vmess://`、`trojan://`、`ss://`（Shadowsocks）、`hy2://` / `hysteria2://`（Hysteria2）
- **普通代理服务器**：`socks://` / `socks5://` / `socks4://` / `socks4a://`、`http://` / `https://`，格式为 `协议://用户名:密码@地址:端口`

链接末尾的 `#备注` 会作为节点名，可以省略；解析不了的行会被跳过并打印告警，不影响其它节点。Secret 的值就是普通多行文本，直接粘贴即可：

```
vless://00000000-0000-0000-0000-000000000000@example.com:443?security=tls&sni=example.com&type=ws&path=%2Fws#节点A
ss://YWVzLTI1Ni1nY206cGFzc3dvcmQ=@203.0.113.10:8388#节点B
socks5://user:pass@203.0.113.10:1080#节点C
http://user:pass@203.0.113.10:8080#节点D
```

SOCKS / HTTP 这几类的用户名和密码都可以省略；`socks://` 等同 `socks5://`；`http://` 端口缺省 80，`https://` 缺省 443 并自动启用 TLS（可用 `?sni=` 和 `?insecure=1` 调整）。密码里带 `@` 或 `:` 也能正确解析，不必手动做 URL 编码。

带 `plugin=` 的 Shadowsocks 插件节点（如 `obfs-local`）不支持，会被跳过。

> `https://` 会被当成「HTTPS 代理服务器」来解析，所以不要把订阅链接粘进 `PROXY_SHARE_LINKS` —— 订阅链接请填 `PROXY_SUBSCRIPTION_URL`。

三种自动启动方式都由 `scripts/setup_proxy.sh` 统一分发，在 Actions 中启动成功后写入 `CHECKIN_PROXY_URL`，签到脚本会自动读取。仍按平台的 `use_proxy` 配置决定是否使用代理，默认 `agentrouter=true`、`anyrouter=false`。

本地运行时也可以直接使用已有代理：

```bash
CHECKIN_PROXY_URL=http://127.0.0.1:7890
PROVIDERS={"agentrouter":{"use_proxy":true}}
```

如果使用订阅脚本，默认会用 `https://www.google.com/generate_204` 测试代理连通性；也可以通过 `PROXY_TEST_URL` 覆盖。

## 开启通知

脚本支持多种通知方式，可以通过配置以下环境变量开启，如果 `webhook` 有要求安全设置，例如钉钉，可以在新建机器人时选择自定义关键词，填写 `AnyRouter`。

### 邮箱通知(STMP)

- `EMAIL_USER`: 发件人邮箱地址/STMP 登录地址
- `EMAIL_PASS`: 发件人邮箱密码/授权码
- `EMAIL_SENDER`: 邮件显示的发件人地址(可选，默认: EMAIL_USER)
- `CUSTOM_SMTP_SERVER`: 自定义发件人 SMTP 服务器(可选)
- `EMAIL_TO`: 收件人邮箱地址

### 钉钉机器人

- `DINGDING_WEBHOOK`: 钉钉机器人的 Webhook 地址

### 飞书机器人

- `FEISHU_WEBHOOK`: 飞书机器人的 Webhook 地址

### 企业微信机器人

- `WEIXIN_WEBHOOK`: 企业微信机器人的 Webhook 地址

### PushPlus 推送

- `PUSHPLUS_TOKEN`: PushPlus 的 Token

### Server 酱

- `SERVERPUSHKEY`: Server 酱的 SendKey

### Telegram Bot

- `TELEGRAM_BOT_TOKEN`: Telegram Bot 的 Token
- `TELEGRAM_CHAT_ID`: Telegram Chat ID

### Gotify 推送

- `GOTIFY_URL`: Gotify 服务的 URL 地址（例如: https://your-gotify-server/message）
- `GOTIFY_TOKEN`: Gotify 应用的访问令牌
- `GOTIFY_PRIORITY`: Gotify 消息优先级 (1-10, 默认为 9)

### Bark 推送

- `BARK_KEY`: Bark 应用的 Key（APP 打开时即可看到）
- `BARK_SERVER`: 自建 Bark 服务器地址 (可选，默认: https://api.day.app)

配置步骤：

1. 在仓库的 Settings -> Environments -> production -> Environment secrets 中添加上述环境变量
2. 每个通知方式都是独立的，可以只配置你需要的推送方式
3. 如果某个通知方式配置不正确或未配置，脚本会自动跳过该通知方式

## 故障排除

- 缺少 `new_api_refresh`：从 Application / 存储面板获取，不要用 `new_api_has_session` 代替。
- 刷新接口返回 401 / 403：重新登录，更新 `ANYROUTER_ACCOUNTS` 中的刷新 Cookie；检查 Actions 是否配置了 `CHECKIN_STATE_KEY`。
- 解密失败：确认密钥未改变；若主动更换密钥，删除旧 `login-state-v2-` 缓存并重新导入有效凭据。
- 提示账号正在运行：先确认没有并发进程；本地进程被强制结束后，可移除 `.auth_state` 中对应的 `.lock` 文件。不要删除正在使用的锁。
- 返回 HTML、跳转或验证码页面：检查域名和 WAF；需要交互验证时在站点页面完成操作，脚本无法确认状态时会停止提交。
- 旧版站点认证失败：确认其确实使用 session，并核对 `api_user` 和 Provider 路径。不要把新版配置改回旧 session 教程。

## 本地开发环境设置

如果你需要在本地测试或开发，请按照以下步骤设置：

```bash
# 安装所有依赖
uv sync --dev

# 安装 CloakBrowser 浏览器
uv run python -m cloakbrowser install
# 如需使用本地浏览器，可设置 CLOAKBROWSER_BINARY_PATH=/path/to/browser

# 创建 .env 文件并配置（注意：JSON 必须是单行格式）
# 示例：
# ANYROUTER_ACCOUNTS=[{"name":"账号1","auth_mode":"refresh","cookies":{"new_api_refresh":"从 Application 复制"}}]
# PROVIDERS={"agentrouter":{"domain":"https://agentrouter.org"}}
# PROXY_SUBSCRIPTION_URL=https://example.com/sub?token=xxx
# PROXY_SHARE_LINKS=vless://uuid@203.0.113.10:443?security=reality&pbk=xxx#节点A
# CHECKIN_PROXY_URL=http://127.0.0.1:7890

# 运行签到脚本
uv run checkin.py
```

## 测试

```bash
uv sync --dev

# 浏览器相关测试或本地登录可安装 CloakBrowser，或设置 CLOAKBROWSER_BINARY_PATH 指向本地浏览器
uv run python -m cloakbrowser install

# 运行测试
uv run pytest tests/

# 查看测试覆盖率
uv run pytest tests/ --cov=. --cov-report=html
```

## 贡献指南

欢迎贡献代码！在提交 Pull Request 之前，请阅读[贡献指南](CONTRIBUTING.md)。

### 代码质量

本项目使用以下工具确保代码质量：

- **Ruff**: 代码风格检查和格式化
- **MyPy**: 静态类型检查
- **Bandit**: 安全漏洞扫描
- **Pytest**: 自动化测试
- **pre-commit**: Git 提交前自动检查

所有 Pull Request 会自动运行以下检查：

- ✅ 代码风格检查（Ruff Lint & Format）
- ✅ 类型检查（MyPy）
- ✅ 安全扫描（Bandit）
- ✅ 测试运行（Pytest）
- ✅ 测试覆盖率报告（Codecov）

### 本地开发

```bash
# 安装开发依赖
uv sync --dev

# 安装 pre-commit 钩子
uv run pre-commit install

# 运行代码检查
uv run ruff check .
uv run ruff format .
uv run mypy .
uv run bandit -r . -c pyproject.toml

# 运行测试
uv run pytest tests/ --cov=.
```

## 免责声明

本脚本仅用于学习和研究目的，使用前请确保遵守相关网站的使用条款.
