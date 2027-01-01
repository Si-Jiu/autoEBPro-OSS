# Wiseman Auto Score (Web Edition)

前后端分离、单容器一键部署的 Wiseman 平台（English Builder）自动登录、课程获取与 SCORM 1.2 自动提交 Web 应用。

> 参考仓库 `ref_auto_eb_score/` 仅用于前期协议调研，已加入 `.gitignore` 与 `.dockerignore`，**不会打包进 Docker 镜像**。

---

## 核心特性

1. **VNC 远程浏览器登录 + 纯 HTTP 自动化**：
   - 使用 Python `FastAPI` + `httpx` 异步客户端处理课程获取与 SCORM 提交。
   - **常规香港账号**：Portal 登录接口强制要求 Cloudflare Turnstile，而后端无法在自托管域名下渲染官方 `siteKey`。登录时后端为每次登录启动独立的 `Xvfb` 虚拟显示器 + `x11vnc` + **原生 Chromium 子进程**（独立临时 `--user-data-dir`，交互挑战期间零 Playwright/CDP 控制、无自动填表/自动提交），前端通过 noVNC 经 WebSocket 嵌入显示该远程浏览器画面。用户手动输入账号密码、完成 Turnstile 验证并登录后点击「我已完成登录」，后端优雅关闭浏览器（`SIGTERM`，超时才兜底 `SIGKILL`）刷新 profile，再以 Playwright 重新打开同一 profile 并通过持久化认证 Cookie 调用 `/api/user/auth/refresh` 换取 `accessToken` / `refreshToken`；随后通过 `GET /api/user/programmes`、`POST /api/user/auth/otp/launch` 完成 SSO 跳转建立 LMS `JSESSIONID`。后续请求为纯 HTTP，401 时自动刷新 token。
   - 依赖系统命令 `Xvfb`、`x11vnc`、`xdotool` 与 Chromium/Chrome；Docker 镜像已内置，本机运行时需自行安装（见下文）。
   - **旧版 `hkcnp*` 账号**：自动路由至 `https://2021-lms1.wiseman.com.hk/lms/user/login.do`。
   - **SCORM 1.2 交互**：完整复现 `selectLesson.do` → `ping.do` → `init.fdo` → `commit.do`，直接设置 `cmi.core.score.raw` 与 `cmi.core.lesson_status`（`completed` / `incomplete`）并提交。
2. **会话隔离与安全**：
   - **不持久化存储用户明文账号密码**；VNC 登录不再由后端自动填写或提交表单，临时浏览器 profile 在登录完成/取消/超时后自动销毁。
   - 每个用户会话拥有独立的内存 `httpx.AsyncClient` 与 `CookieJar`，支持空闲滑动过期自动清理与用户主动登出（同时注销上游 LMS 与 Portal 会话）；直接 token 登录路径拒绝重复提交/复用已用 Turnstile token。
3. **可控批量提交与实时回传**：
   - 支持按主课程 / Extended Speaking / Extended Writing 分区、类别（Teacher's Pick / Student's Pick）、状态与分数阈值筛选并勾选单元。
   - 支持固定/随机目标分数、单元间随机延时防限流、失败自动指数退避重试。
   - 通过 **SSE (`text/event-stream`)** 实时推送执行状态与日志，支持中途安全停止；清晰区分**密码错误 / 请求限流 / 异地重复登录 / 登录失效 / 系统维护 / 接口异常**。
4. **账号托管**：
   - 用户登录后可选择开启账号托管，进入「账号托管」管理面板设置每次提交的**分数范围**（`score_min` ~ `score_max`，0–100），并可随时暂停、恢复、立即执行或删除托管。
   - 托管后由服务端定时在后台自动完成**所有等级中所有尚未完成的作业**（仅提交状态为 `new` / `incomplete` 的单元；已完成单元不会重复提交），每轮使用当前分数范围内的随机分数。
   - 执行计划**不由用户设置**，统一由服务端环境变量 `HOSTING_SCHEDULE` + `HOSTING_TIMEZONE` 决定，默认 `0 0 * * 0`（**每周日 00:00**，`Asia/Hong_Kong` 时区）；面板仅只读展示当前计划、下次执行时间与历史运行记录。
   - 托管凭证（会话 Cookie / Token 状态，**不是账号密码**）经 Fernet 加密后保存在本地 SQLite 中；系统始终不保存用户密码。凭证失效时托管进入 `needs_reauth` 状态并暂停自动执行，用户重新登录同一账号后自动恢复凭证与后续计划。
   - 托管账号从面板或普通页面登出时不会注销上游会话，以免影响后台托管；同一账号存在交互式任务时，定时轮次会自动跳过，避免并发冲突。

---

## 快速部署（Docker）

> 镜像内置 Chromium、`Xvfb` 与 `x11vnc`。登录时后端在容器内创建虚拟显示器，前端通过 noVNC 直接显示远程浏览器画面，无需把任何端口或桌面暴露到宿主机，因此适用于无图形界面的服务器和 Docker 部署。

### 方式一：使用 Docker Compose（推荐）

```bash
docker compose up -d --build
```

启动后访问：`http://localhost:8000`

Compose 会创建命名卷 `hosting-data` 并挂载到容器内 `/app/data`，用于持久化托管数据库与加密密钥；账号托管相关环境变量见下文「环境变量说明」。

### 方式二：直接使用 Docker CLI

```bash
# 构建镜像
docker build -t wiseman-auto-score .

# 运行容器（挂载持久化数据卷以保存账号托管数据）
docker run -d \
  --name wiseman-auto-score \
  -p 8000:8000 \
  -e SESSION_TTL_SECONDS=1800 \
  -e HOSTING_SCHEDULE="0 0 * * 0" \
  -e HOSTING_TIMEZONE="Asia/Hong_Kong" \
  -v wiseman-hosting-data:/app/data \
  wiseman-auto-score
```

> **备份与迁移**：`/app/data` 同时包含托管数据库 `hosting.db`（及 WAL 文件）与自动生成的加密密钥 `hosting.key`。备份或迁移时必须整体保留该目录（包括 `hosting.key`）。密钥丢失或与数据库不匹配时，已保存的托管凭证无法解密，需要重新登录并重新开启托管（或删除/重建托管记录）。若通过 `HOSTING_ENCRYPTION_KEY` 提供密钥，请妥善保管该环境变量值，且不要与数据分离。

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `8000` | 服务监听端口 |
| `SESSION_TTL_SECONDS` | `1800` | 服务端内存会话空闲超时时间（秒） |
| `SESSION_CLEANUP_INTERVAL` | `60` | 过期会话后台清理周期（秒） |
| `UPSTREAM_TIMEOUT` | `30.0` | 请求 Wiseman 上游接口的超时时间（秒） |
| `LOGIN_BROWSER_TIMEOUT` | `300.0` | 等待用户在 VNC 浏览器中手动完成登录的超时时间（秒） |
| `CHROMIUM_PATH` | 自动探测 | 指定 Chromium/Chrome 可执行文件路径；未设置时依次探测常见系统路径或 `PATH` |
| `TZ` | `Asia/Hong_Kong` | 容器/浏览器与诊断日志时区（镜像已安装 `tzdata`） |
| `STATIC_DIR` | `/app/static`（容器内）或 `frontend/dist` | 前端静态资源目录 |
| `HOSTING_DB_PATH` | 容器内 `/app/data/hosting.db`；本地 `./data/hosting.db` | 账号托管 SQLite 数据库路径；数据目录权限为 `0700`，数据库及 WAL 文件权限为 `0600` |
| `HOSTING_ENCRYPTION_KEY` | 自动生成到数据目录下的 `hosting.key`（权限 `0600`） | 托管凭证加密用的 Fernet 密钥。未设置时首次启动在数据目录生成并复用 `hosting.key`；若已有密钥文件权限过宽（组/其他用户可访问）将拒绝启动；密钥丢弃或与数据库不匹配时需重新开启托管 |
| `HOSTING_SCHEDULER_INTERVAL` | `30` | 调度器扫描到期账号的周期（秒） |
| `HOSTING_MAX_CONCURRENCY` | `1` | 同时执行的托管轮次上限 |
| `HOSTING_SCHEDULE` | `0 0 * * 0` | **所有托管账号统一**的 5 段 cron 执行计划，默认每周日 00:00；仅由服务端环境变量决定，用户不可在面板修改；启动时校验合法性，修改后需重启生效 |
| `HOSTING_TIMEZONE` | `Asia/Hong_Kong` | 解释 `HOSTING_SCHEDULE` 的 IANA 时区（如 `Asia/Hong_Kong`）；启动时校验合法性 |

---

## 本地开发与联调

### 1. 后端服务

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt

# 安装系统依赖（VNC 登录需要 Xvfb、x11vnc、xdotool 与 Chromium/Chrome）
# Arch:   sudo pacman -S xorg-server-xvfb x11vnc xdotool chromium
# Debian: sudo apt install xvfb x11vnc xdotool chromium

# 如系统未安装 Chromium/Chrome，也可安装 Playwright 自带浏览器：
# playwright install chromium

# 启动后端 API（默认 8000 端口；VNC 登录不依赖本机 DISPLAY）
PYTHONPATH=backend uvicorn app.main:app --reload --port 8000

# 运行后端单元与集成测试
PYTHONPATH=backend pytest backend/tests -v
```

### 2. 前端开发服务器

```bash
cd frontend
npm install
npm run dev
```

Vite 开发服务器默认监听 `http://localhost:5173`，并将 `/api/*` 自动代理至 `http://127.0.0.1:8000`。

### 3. 生产构建（单端口托管）

```bash
cd frontend && npm run build
cd ..
PYTHONPATH=backend uvicorn app.main:app --host 0.0.0.0 --port 8000
```

---

## API 接口说明

所有鉴权接口通过请求头 `X-Session-Token: <session_token>` 传递临时会话凭证（SSE 接口额外支持 `?token=` 查询参数兜底）。

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/health` | 健康检查，返回 `{"status": "ok"}` |
| `GET` | `/api/auth/turnstile` | 获取 Portal 登录所需的 Cloudflare Turnstile 配置（`siteKey`、`login.required` 等） |
| `POST` | `/api/auth/login` | 提交 `{username, password, turnstile_token}` 直连上游校验（常规账号必须提供一次性 `turnstile_token`；同一 token 不可重复提交）；`hkcnp*` 旧版账号使用账号密码直连。登录成功后返回 `session_token`、用户信息、课程、级别与当前单元列表 |
| `POST` | `/api/auth/browser/start` | 提交 `{username}`。旧版 `hkcnp*` 账号返回 `{mode:"legacy"}`；常规账号启动 Xvfb + x11vnc + 原生 Chromium 远程浏览器（无 Playwright/CDP 自动化、无自动填表），返回 `{mode:"vnc", session_id, ws_path, expires_in}` |
| `WS` | `/api/auth/browser/{session_id}/vnc` | noVNC 连接的后端 WebSocket 代理，转发到本地 x11vnc |
| `POST` | `/api/auth/browser/{session_id}/complete` | 用户点击「我已完成登录」后调用：优雅关闭浏览器刷新 profile，重开同一 profile 用持久化认证 Cookie 刷新并捕获 token，继续获取课程并创建会话，返回登录响应 |
| `POST` | `/api/auth/browser/{session_id}/cancel` | 取消登录并销毁虚拟浏览器与 VNC 会话 |
| `POST` | `/api/auth/logout` | 退出登录并销毁服务端会话与上游 Cookie |
| `GET` | `/api/session/status` | 检查当前会话存活状态、剩余有效期与正在运行的任务 ID |
| `GET` | `/api/courses/lessons` | 获取单元列表，可选 `?level_id=<id>&programme_id=<id>` 切换级别或课程 |
| `POST` | `/api/tasks` | 提交勾选的 `lessons` 与 `config`，启动异步顺序刷分任务，返回 `task_id` |
| `GET` | `/api/tasks/{task_id}` | 获取任务实时汇总状态与历史日志（轮询兜底） |
| `POST` | `/api/tasks/{task_id}/cancel` | 安全取消正在运行的批量任务 |
| `GET` | `/api/tasks/{task_id}/events` | SSE 事件流（`task_started`、`item_waiting`、`item_started`、`item_retry`、`item_succeeded`、`item_failed`、`task_finished`、`task_cancelled`、`task_failed`） |
| `GET` | `/api/hosting` | 获取当前账号的托管配置与状态（`enabled`、`status`、`score_min`、`score_max`、只读的 `schedule`/`timezone`、`next_run_at`、最近运行汇总与历史）；未开启时返回 `{"hosting": null}` |
| `PUT` | `/api/hosting` | 提交 `{enabled, score_min, score_max}`（`0 ≤ score_min ≤ score_max ≤ 100`）开启/更新/暂停托管；首次开启会加密保存当前会话凭证，仅修改分数范围不会改变下次执行时间 |
| `POST` | `/api/hosting/run-now` | 将当前已启用账号的下次执行时间设为当前并唤醒调度器立即补跑一轮；已有运行中轮次返回 `HOSTING_CONFLICT` |
| `DELETE` | `/api/hosting` | 取消当前账号的托管、删除运行记录并擦除保存的加密凭证；若当前账号没有有效的交互式会话，会尽力调用上游登出清理托管会话 |

### 账号托管说明

- **仅补未完成**：每轮托管会遍历当前课程下**所有等级的所有单元**，仅对状态为 `new` / `incomplete` 且可选的单元提交 `completed` 与随机分数，已完成的作业不会重复提交。
- **分数范围**：由用户在管理面板设置 `score_min` ~ `score_max`，每个单元在该闭区间内随机取分。
- **不保存密码**：托管仅加密保存登录后的会话凭证（Cookie / Token 状态）；登录密码在登录完成后即丢弃。
- **`needs_reauth` 恢复**：若托管执行过程中凭证失效（如被登出或过期），账号状态变为 `needs_reauth` 并暂停定时执行；用户重新登录同一账号即可自动刷新保存的凭证并恢复后续计划，也可在面板中重新验证后恢复。
- **计划时间**：`next_run_at`、`last_run_at` 等时间均为 UTC ISO 格式；实际触发按 `HOSTING_SCHEDULE` + `HOSTING_TIMEZONE` 计算，默认香港时间每周日 00:00。环境变量计划变更后需重启服务生效。
- **单进程运行**：内存会话、托管调度器与交互式令牌同步监听均保存在单个进程内，托管 SQLite 也按单进程访问设计。请以单进程、单副本方式运行（不要使用多个 uvicorn worker 或多个容器副本共享同一数据库），否则可能出现重复轮次、任务跳过失效与会话/凭证同步不一致。
- **时区与夏令时**：计划按 `HOSTING_TIMEZONE` 的本地时间计算后再转为 UTC。对于存在夏令时切换的时区，若计划落在跳变/重复时段附近，cron 的下一次触发时刻可能落在跳变后的等价时间或首次出现时刻（默认 `Asia/Hong_Kong` 无夏令时，不受影响）；如使用夏令时时区，建议避开当地时间 01:00–03:00 的切换窗口。
- **数据安全**：托管数据目录为 `0700`，数据库文件与 `hosting.key` 为 `0600`；删除托管时会清理并擦除对应凭证存储。请同时备份 `/app/data` 中的 `hosting.db`（含 WAL）与 `hosting.key`。

### 错误码规范

错误响应格式为 `{"error": {"code": "<ERROR_CODE>", "message": "..."}}`：

- `INVALID_CREDENTIALS`：账号或密码错误
- `TURNSTILE_FAILED`：Cloudflare Turnstile 人机验证未通过或已过期
- `BROWSER_LOGIN_ERROR`：登录浏览器窗口启动失败、等待超时或流程异常
- `RATE_LIMITED`：触发 Wiseman 速率限制
- `DUPLICATE_LOGIN`：账号在其他设备登录导致当前会话被踢出
- `SESSION_EXPIRED`：会话超时或失效
- `SYSTEM_MAINTENANCE`：Wiseman 平台维护中
- `UPSTREAM_ERROR`：上游接口网络或服务异常
- `TASK_CONFLICT`：当前会话已有任务在执行中
- `HOSTING_DISABLED`：托管功能未开启或配置不可用
- `HOSTING_CONFLICT`：该账号已有托管轮次或任务正在执行
- `HOSTING_NOT_FOUND`：当前账号不存在托管记录
- `HOSTING_REAUTH_REQUIRED`：托管凭证已失效，需要重新登录以恢复托管
- `VALIDATION_ERROR` / `NOT_FOUND`：参数校验失败或资源不存在
