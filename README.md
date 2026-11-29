# Garmin MCP China — ChatGPT 网页端与桌面端

本项目基于 [BorisBW/garmin-mcp-cn](https://github.com/BorisBW/garmin-mcp-cn)，原始上游为 [Taxuspt/garmin_mcp](https://github.com/Taxuspt/garmin_mcp)。保留 MIT 许可证。

此版本面向个人健康与运动数据分析，支持官方 Personal API Key 和原有 Connect 会话两种接入。Personal 模式开放 16 个读取工具，Connect 模式保留 79 个经过审阅的读取工具。写入、删除、上传、安排训练和重新加载数据的工具不对 MCP 客户端开放。

## 本次更新

- 参考 [garmin-connect-plugin-for-dsh](https://github.com/Likenttt/garmin-connect-plugin-for-dsh/blob/main/README.zh-CN.md) 和 [Garmin 官方 Python 客户端](https://github.com/garmin/connect-personal-api-python)，增加官方 Personal API Key 模式。复用现有 Python / requests，无需安装 Node 或迁移到 TypeScript。
- MCP 继续作为客户端协议，底层通过官方 HTTPS API 读取数据。新 Mac 安装默认使用 Personal API；直接运行 CLI 仍默认 `connect`，避免现有配置自动切换。
- 两种模式的同步网络调用移到工作线程，避免堵住 MCP 事件循环。Personal 模式增加提前刷新、401 后仅刷新并重试一次、429 冷却期、连接/读取超时、响应大小限制和 60 秒内存缓存。
- 隧道 `run` / `doctor` 复用配置中保存的 MCP 命令，不再额外进行一次 Garmin 登录。切换模式需要重新 `configure` 或 `setup`。
- 升级到 `garminconnect==0.3.17`，使用其原生认证，完全移除 Garth。
- 首次登录和凭证复用都明确选择中国区；默认中国区凭证目录是 `~/.garminconnect-cn`。
- 登录凭证采用 `garmin_tokens.json`。旧 `oauth1_token.json` / `oauth2_token.json` 无法转换，需要重新登录。
- 使用 MCP SDK 1.x 的 Streamable HTTP 支持；保留 STDIO。HTTP 仅绑定本机回环地址。
- 支持 OpenAI 官方 Secure MCP Tunnel，让 ChatGPT 网页端调用本机服务。
- 修正压力汇总丢弃有效 0 值的问题；睡眠阶段缺失时保留其余有效指标。
- 更新 Garmin Coach 训练详情查询，消除对旧 `garmin.garth` 接口的调用。

## 推荐：官方 Personal API

在[佳明中国 Key 页面](https://connect.garmin.cn/app/settings/personalApiToken)或[国际区 Key 页面](https://connect.garmin.com/app/settings/personalApiToken)登录、阅读条款并生成自己的 Key。Key 只显示一次，不要粘贴到 AI 对话。参考 [Garmin 官方申请说明](https://developer.garmin.com/gc-developer-program/personal/personal-api/)。

```bash
# 交互式隐藏输入 Key，验证成功后保存；不需要输入 Garmin 邮箱/密码
uv run --locked garmin-mcp-auth --china --provider personal

# 本地 STDIO MCP
uv run --locked garmin-mcp --china --provider personal

# 或本地 HTTP MCP
uv run --locked garmin-mcp --china --provider personal --transport streamable-http --port 8000
```

中国区 Key 默认保存在 `~/.config/garmin-mcp/personal-cn.key`，国际区为 `~/.config/garmin-mcp/personal-global.key`；新写入文件权限为 `0600`。访问令牌仅保留在进程内存，不写入磁盘。可用 `--api-key-file /absolute/private/path/key` 指定文件，或用 `GARMIN_PERSONAL_API_KEY_FILE` / `GARMIN_PERSONAL_API_KEY` 注入（二选一）。`GARMIN_PROVIDER=personal` 等价于 CLI 的 `--provider personal`。不支持把实际 Key 作为命令行参数传入。

用 `--global` 替换 `--china` 可使用国际区。中国区固定请求 `personal.connectapi.garmin.cn`，国际区固定请求 `personal.connectapi.garmin.com`，不会跨区重试或回退到网页登录。Key 到期或撤销后需在官网重新生成，并运行 `garmin-mcp-auth --china --provider personal --force-reauth`；只有新 Key 验证成功才替换本机文件。

已有 ChatGPT 隧道切换到 Personal 模式：

```bash
uv run --locked garmin-mcp-auth --china --provider personal
uv run --locked garmin-mcp-web configure --china --provider personal \
  --tunnel-id YOUR_TUNNEL_ID --tunnel-client "$PWD/.bin/tunnel-client"
bash start_web.command
```

切换后重新连接客户端以刷新工具列表。`run` / `doctor` 使用隧道已保存的 MCP 命令；仅在启动时传 `--provider` 不会改写已有配置。若使用自定义 Key 文件，在认证和 `configure` 两条命令中都指定同一个 `--api-key-file`。两把 Key 用途不同：Garmin Personal Key 用于读取佳明数据，OpenAI 运行密钥用于隧道。

| Personal 工具 | 数据范围 |
| --- | --- |
| `get_stats` | 每日健康/活动汇总，保留 V2 `data` 包装 |
| `get_sleep_data` / `get_sleep_summary` | 完整睡眠 / Garmin 原生睡眠摘要 |
| `get_heart_rates` / `get_hrv_data` / `get_spo2_data` | 心率 / HRV / 血氧及可用时序 |
| `get_daily_steps` / `get_daily_stress` | 每日步数 / 压力统计，最多 28 天 |
| `get_body_battery` | 身体电量报告及可用时序，最多 31 天 |
| `get_body_composition` / `get_hydration_data` | 体重身体成分 / 单日补水 |
| `get_fitnessage_data` / `get_userprofile_settings` | 健康年龄 / 个人设置 |
| `get_activities` / `get_activities_by_date` / `get_activity` | 分页活动列表 / 日期筛选 / 完整活动详情 |

Personal 模式保留上游原始字段、`null`、空数组和有效零值，不套用 Connect 模式的精简字段格式；同名工具的返回结构可能不同，以当前工具描述为准。所有日期严格使用 `YYYY-MM-DD`。活动列表每页最多 100 条，默认 20 条，用 `start` / `limit` 继续翻页，不能把一页当成完整历史。范围查询包含首尾，未单列的范围最多 366 天。

Personal 当前未接入训练准备度、训练状态、全日呼吸曲线、设备和训练库等工具。需要这些数据时，显式使用原有 `--provider connect`。Personal 调用失败不会自动切到 Connect。API 不能解决电脑休眠、断网或隧道自身断线；缓存最多延迟 60 秒，超时限制为连接 5 秒、读取 15 秒，不是整个多次请求流程的总时长。

## ChatGPT 网页端推荐路径

ChatGPT → OpenAI Secure MCP Tunnel → 本机 tunnel-client → 本机 Garmin MCP → 佳明中国。

需要三个独立条件：

1. 在本机配置佳明中国 Personal API Key；或选择原有 Connect 认证（可能需要验证码）。
2. OpenAI Platform 中创建关联当前 ChatGPT 工作区的 MCP Tunnel，并有运行它的 API key。运行密钥需要 Tunnels Read + Use 权限；管理隧道需要 Read + Manage。
3. ChatGPT 当前账号允许添加自定义 MCP 服务。在 Plugins 页面选择 Add custom MCP server，Connection 选择 Tunnel，并安装产生的私有插件。

参考：[OpenAI Secure MCP Tunnel 官方说明](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)、[ChatGPT 自定义 MCP 接入说明](https://developers.openai.com/plugins/deploy/connect-chatgpt)。

运行服务的电脑需要保持开机联网，隧道进程需要持续运行。本项目不会自动导入全部历史数据，也不包含定时报告。

### Mac 安装

需要 Git；安装脚本会在缺少 uv 时从其官方来源安装 uv，并由 uv 准备 Python 3.12。

```bash
git clone https://github.com/jhqwyz/garmin-mcp-cn.git
cd garmin-mcp-cn
bash install_mac.command
```

安装程序会：安装锁定的依赖 → 下载并校验 OpenAI 官方 tunnel-client → 在终端隐藏输入并验证佳明中国 Personal API Key → 接收 Tunnel ID → 隐藏输入 OpenAI 运行密钥 → 检查并运行隧道。需要原有账号密码模式时使用 `GARMIN_PROVIDER=connect bash install_mac.command`。

佳明密码和验证码不保存到项目配置，不发给 ChatGPT。首次输入的 OpenAI 运行密钥默认保存到本机：macOS 使用系统钥匙串；Linux 保存在 `~/.config/garmin-mcp/tunnel-keys/<配置名>.key`（明文，仅当前用户可读写）。密钥按配置名分别保存，通过环境变量传递给隧道进程，不写入启动参数、项目文件或隧道配置。需要分析的佳明查询结果会经隧道发送到 OpenAI。

创建隧道与运行密钥：

- [Platform 隧道管理](https://platform.openai.com/settings/organization/tunnels)
- [Platform 运行 API key](https://platform.openai.com/settings/organization/api-keys)

隧道创建后，确保它关联当前 ChatGPT 工作区。保持安装终端运行，在 [ChatGPT Plugins](https://chatgpt.com/plugins) 中添加自定义 MCP，选择 Tunnel，填入同一个 Tunnel ID，然后创建并安装插件。

之后重新启动已配置的隧道：

```bash
bash start_web.command
```

首次输入后，后续启动会自动读取保存的运行密钥。如需更换密钥，运行：

```bash
bash start_web.command --new-key
```

也可通过 `CONTROL_PLANE_API_KEY` 或 `OPENAI_API_KEY` 环境变量临时覆盖保存的密钥，不会修改已保存的值。`--new-key` 会提示输入并保存新密钥。

### 分步安装 / Linux

```bash
uv sync --locked --no-dev
uv run --no-dev python scripts/install_tunnel_client.py
uv run --no-dev garmin-mcp-auth --china --provider personal
uv run --no-dev garmin-mcp-web setup --china --provider personal --tunnel-id YOUR_TUNNEL_ID --tunnel-client "$PWD/.bin/tunnel-client"
```

单独检查已配置的隧道：

```bash
uv run --no-dev garmin-mcp-web doctor --china --tunnel-client "$PWD/.bin/tunnel-client"
```

分步安装或 Linux 用户可以在 `garmin-mcp-web` 命令后加上 `--new-key` 来更换已保存的密钥。默认配置名为 `garmin-cn`，自定义配置使用 `--profile` 指定。

官方安装器按当前操作系统与架构选择 `openai/tunnel-client` 的最新正式发行，校验 GitHub 提供的 SHA-256 后，只解压该二进制文件。

## 本地 MCP 客户端

Personal API 方式见上文。原有 Connect 模式先认证，再把以下命令配置为 STDIO 服务：

```bash
uv run --locked --no-dev garmin-mcp-auth --china --provider connect
uv run --locked --no-dev garmin-mcp --china --provider connect
```

本地 Streamable HTTP 测试：

```bash
uv run --locked --no-dev garmin-mcp --china --provider connect --transport streamable-http --port 8000
```

地址是 `http://127.0.0.1:8000/mcp`。该地址仅在本机可访问。ChatGPT 网页端使用隧道连接，不直接连接 localhost。

## 认证与凭证

以下条目用于原有 Connect 模式；如设置过 `GARMIN_PROVIDER=personal`，请增加 `--provider connect`。

- 全球区：`garmin-mcp-auth --global` 和 `garmin-mcp --global`；全球区默认凭证目录为 `~/.garminconnect`。
- 自定义凭证目录：使用 `--token-path` 或 `GARMINTOKENS`。
- 验证现有凭证：`garmin-mcp-auth --china --verify`。
- 重新认证：`garmin-mcp-auth --china --force-reauth`。新认证失败时保留原凭证。
- 新版上游会自动刷新令牌。只有刷新凭证到期或被撤销等情况才需要重新登录。
- 不要把凭证文件提交到 Git。凭证文件权限由上游限定为仅当前用户可读写。

兼容 `GARMIN_EMAIL` / `GARMIN_PASSWORD` 及对应 `_FILE` 输入，但日常使用建议在终端完成交互认证，服务端仅复用凭证。

## 数据与分析边界

可读取活动、睡眠、心率、HRV、压力、身体电量、体重等已有记录；训练状态等附加数据使用 Connect 模式。哪些指标可用取决于接入方式、设备与账号。

缺失数据和请求失败均表示不可用，不能作为零值。分析睡眠时间时优先使用 GMT 字段，再转换到 Asia/Shanghai，避免部分中国区账号本地时间字段重复偏移的问题。

## 验证

默认验证不需要真实账号，也不修改佳明数据：

```bash
uv sync --locked
uv run --locked pytest tests/unit tests/integration -q
```

测试覆盖 Personal 区域隔离、JWT 刷新、401/403/429、缓存、并发刷新、日期/分页校验、错误脱敏和 Key 安全替换，以及中国区会话复用、只读限制、压力 0 值统计、两种模式的 STDIO / Streamable HTTP 协议和隧道密钥处理。测试不调用真实 Garmin 服务。

真实账号验证需配置对应地区的 Key 后在本机完成：`garmin-mcp-auth --china --provider personal --verify`，再通过 MCP 读取一个已有睡眠/活动日期、重启后复查。Connect 则验证首次认证、重启凭证复用和自动刷新。不将模拟测试描述为真实账号连通性验证。

2026-11-17 本机中国区验收：Personal Key 认证成功；官方睡眠、活动接口真实读取成功；STDIO MCP 初始化发现 16 个工具，`get_sleep_summary`（2026-11-16）和 `get_activities` 均成功返回数据。此记录不包含国际区或长时间令牌轮换验证。
