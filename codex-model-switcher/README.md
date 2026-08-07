# Codex 模型热切换工具 v2（聚合代理版）

在**官方 Codex 桌面端**（不是 Kun）的模型选择器里，把所有模型放进**同一个下拉列表**，
并且**切换模型不用重启 Codex**。实现上吸收了：

- **codex-bridge 的槽位 / 热读配置**：本地聚合 Router + 固定槽位，每个槽位绑定一个真实上游模型；
- **opencodex 的 models_cache 失效**：写 `~/.codex/models_cache.json`（`fetched_at=2000-01-01`），
  强制 Codex 刷新模型栏，避免重启桌面端。

## 原理（v2 架构）

```
 Codex Desktop                    本工具
 ┌──────────────┐   /v1/responses  ┌──────────────────┐  按槽位路由   ┌──────────────┐
 │ model = 槽位1 │ ───────────────▶ │ 本地聚合 Router    │ ───────────▶ │ DeepSeek API │
 │ 模型选择器:    │                  │ 127.0.0.1:15722   │ ───────────▶ │ Agnes API    │
 │ DeepSeek...  │ ◀─────────────── │ 每次请求热读目录    │ ◀─────────── │ GLM API ...  │
 │ Agnes...     │  model_catalog   │ Responses↔Chat     │              └──────────────┘
 └──────────────┘                  └──────────────────┘
```

1. `config.toml` 只写一次（`apply` 命令）：
   - `model_provider = "openai"`
   - `openai_base_url = "http://localhost:15722/v1"`
   - `model_catalog_json = ".../codex-model-switcher/model-catalog.json"`
2. 模型选择器显示什么由 `model-catalog.json` 决定：每个**槽位**一条，`display_name` 是真实模型名
   （如 DeepSeek V4 Pro、Agnes 2.5 Flash）。
3. Codex 发请求时 `model` 字段是槽位名（如 `slot-1`），Router 按槽位找到真实上游模型并转发。
4. **热读**：Router 每个请求都重新读 `catalog.json`，改槽位立即生效，不用重启 Router。
5. **免重启 Codex**：每次改槽位后自动写 `models_cache.json` 强制缓存失效，模型栏即时刷新。
6. 协议转换：`wire_api = "responses"` 的上游直接透传；`wire_api = "chat"` 的上游自动把
   Responses 转成 `/chat/completions` 再转回（SSE 流式），`apply_patch` / `shell_command`
   等 Codex 本地工具层原样保留。

## 快速开始

1. 双击 `启动模型切换器.bat` 打开 Web 界面；或命令行：

```powershell
python codex_switcher.py list                          # 首次运行自动生成模型库+槽位
python codex_switcher.py switch agnes/agnes-2.5-flash  # 把模型绑到一个槽位并应用
python codex_switcher.py apply                         # 写 config.toml（会自动备份）
python codex_switcher.py router --start               # 后台启动聚合 Router
```

2. 在 Codex 桌面端：完全退出并重新打开一次（让 `config.toml` 生效）。
   之后**所有模型都在同一个下拉里**，切换模型不再需要重启。

> 第一次 `apply` 前会自动备份原 `config.toml` 到 `backups\bridge-*.toml`，
> 用 `revert` 可一键还原。

## Web 界面（推荐）

双击 `启动模型切换器.bat` 打开 http://127.0.0.1:<端口>/ ，界面里可以：

- **Provider 管理**：`添加 / 更新 Provider` 表单直接增改 provider（id / 名称 / wire_api / base_url / env_key / 模型列表）；
  表格每行也可就地编辑`模型（逗号分隔）`后点`保存`，删除按钮移除 provider 及其槽位；
- **槽位绑定**：每个槽位选 provider + 模型（模型输入框带该 provider 的模型联想），保存即同步 config.toml；
- 所有保存操作自动执行 `apply`（写目录 + 失效 models_cache + 必要时更新 config.toml），不用敲命令。

## 常用命令

```
python codex_switcher.py list                          # 模型库 + 槽位绑定
python codex_switcher.py slots                         # 只看槽位
python codex_switcher.py switch <模型>                  # 自动找 provider 绑定槽位
python codex_switcher.py switch <provider>/<模型>       # 显式指定 provider
python codex_switcher.py switch <provider>/<模型> --slot 3   # 指定槽位
python codex_switcher.py slot 3 <provider>/<模型>       # 设置指定槽位
python codex_switcher.py apply [--port 15722]          # 写 config.toml + 目录 + 失效缓存
python codex_switcher.py router --start / --stop / --status   # Router 管理
python codex_switcher.py revert                        # 还原 config.toml
python codex_switcher.py providers                     # provider 列表
python codex_switcher.py probe <provider-id>           # 探测该 provider 的 /models
python codex_switcher.py add <id> --base-url ... --wire-api chat --models a,b --env-key XXX_API_KEY
python codex_switcher.py remove <id>
python codex_switcher.py backup / restore <文件>
python codex_switcher.py gui [--gui-port 0] [--no-browser]   # Web 界面
```

通用参数：`--config <路径>`（默认 `~/.codex/config.toml`）、`--catalog <路径>`（默认本目录
`catalog.json`）、`--port <端口>`（Router 端口，默认 `15722`）。

## 模型库 catalog.json

`providers`：每个上游（`id` / `base_url` / `wire_api` / `env_key` / `models`），可用 GUI 的
`添加 / 更新 Provider` 表单或 `add` 命令添加。

`slots`：槽位绑定，`switch` / `slot` 命令或 GUI 修改。旧版 catalog（无 slots）首次运行会自动迁移。

| 认证方式 | 配置 | 说明 |
|---|---|---|
| `env_key` | provider 设置 `env_key` | 从环境变量取 API Key（推荐） |
| `bearer` | provider 设置 `bearer` | 明文 Token（与旧 config 的 `experimental_bearer_token` 同级别） |
| `passthrough` | provider 设置 `requires_openai_auth = true` | 透传 Codex/OpenAI 登录态（GPT 订阅 / chatgpt.com 后端） |

> 提示：GUI 的 `env_key` 输入框如果直接填 `sk-` 开头的 Key，保存时会自动识别为固定 Token（`bearer`），
> 不必先设系统环境变量。探测 `/models` 现在会自动带上认证——之前探测报 401，多半是把 Key 填进了 `env_key`，
> 被当成环境变量名去查导致请求没带 Authorization 头。

设置环境变量示例（设置后需重启 Router）：

```powershell
setx AGNES_API_KEY "sk-xxxx"
```

## 生效时机与注意点

- `apply` / `switch` 会自动：重写 `model-catalog.json` → 失效 `models_cache` → 必要时更新
  `config.toml`（带备份）。Router 每请求热读，改完即生效。
- 若模型栏没刷新：确认 Router 在运行（`router --status`），或手动重启一次 Codex 桌面端。
- 正在进行的任务不会中途换模型；新对话立即使用当前槽位绑定的模型。
- `disable_response_storage` 等原有配置会被保留；其余 config.toml 内容（MCP、插件、项目信任等）
  原样不动。
- 若 Codex Desktop 发来 zstd 压缩请求体：`pip install zstandard` 即可（纯标准库时返回 415 提示）。
- 直连 provider 时若 `probe` 不通：检查网络、API Key、以及上游是否提供 OpenAI 兼容 `/models`。
- GUI 为本地 Web 界面（纯标准库 `http.server`），只监听 `127.0.0.1`。

## 目录结构

```
codex-model-switcher/
├── codex_switcher.py      # 主程序（CLI + Router + Web 界面，纯标准库）
├── catalog.json           # 模型库 + 槽位（首次运行自动生成）
├── model-catalog.json     # 生成给 Codex 的模型目录（apply/switch 时重写）
├── runtime\python\        # 项目自带 Python 3.11（独立运行时，启动脚本优先使用）
├── 启动模型切换器.bat      # 启动 Web 界面
├── 启动聚合路由.bat        # 后台启动 Router
├── router.log / router.pid # Router 后台运行日志与 PID
└── backups\               # config.toml 自动备份
```

> 启动脚本按以下顺序找 Python：`runtime\python\python.exe`（项目自带，推荐）→
> `%USERPROFILE%\.cache\codex-runtimes\...\python.exe`（旧构建环境路径）→ 系统 `python`。
> 系统 `python` 若为 3.9 会因缺少 `tomllib` 启动失败，请优先使用项目自带的 3.11。