# Wiseman Auto Score (Web Edition)

前后端分离、单容器一键部署的 Wiseman 平台（English Builder）自动登录、课程获取与 SCORM 1.2 自动提交 Web 应用。

> 参考仓库 `ref_auto_eb_score/` 仅用于前期协议调研，已加入 `.gitignore` 与 `.dockerignore`，**不会打包进 Docker 镜像**。

---

## 核心特性

1. **纯 HTTP 协议实现（零浏览器依赖）**：
   - 使用 Python `FastAPI` + `httpx` 异步客户端，不依赖 Playwright / Chromium，镜像精简、响应快。
   - **常规香港账号**：对接 `https://portal.wiseman.com.hk/api/user/auth/login`、`GET /api/user/programmes`、`POST /api/user/auth/otp/launch` 并自动完成 SSO 跳转建立 LMS `JSESSIONID`。
   - **旧版 `hkcnp*` 账号**：自动路由至 `https://2021-lms1.wiseman.com.hk/lms/user/login.do`。
   - **SCORM 1.2 交互**：完整复现 `selectLesson.do` → `ping.do` → `init.fdo` → `commit.do`，直接设置 `cmi.core.score.raw` 与 `cmi.core.lesson_status`（`completed` / `incomplete`）并提交。
2. **会话隔离与安全**：
   - **不持久化存储用户明文账号密码**；登录请求结束后密码即丢弃。
   - 每个用户会话拥有独立的内存 `httpx.AsyncClient` 与 `CookieJar`，支持空闲滑动过期自动清理与用户主动登出（同时注销上游 LMS 与 Portal 会话）。
3. **可控批量提交与实时回传**：
   - 支持按主课程 / Extended Speaking / Extended Writing 分区、类别（Teacher's Pick / Student's Pick）、状态与分数阈值筛选并勾选单元。
   - 支持固定/随机目标分数、单元间随机延时防限流、失败自动指数退避重试。
   - 通过 **SSE (`text/event-stream`)** 实时推送执行状态与日志，支持中途安全停止；清晰区分**密码错误 / 请求限流 / 异地重复登录 / 登录失效 / 系统维护 / 接口异常**。

---

## 快速部署（Docker）

### 方式一：使用 Docker Compose（推荐）

```bash
docker compose up -d --build
```

启动后访问：`http://localhost:8000`

### 方式二：直接使用 Docker CLI

```bash
# 构建镜像
docker build -t wiseman-auto-score .

# 运行容器
docker run -d \
  --name wiseman-auto-score \
  -p 8000:8000 \
  -e SESSION_TTL_SECONDS=1800 \
  wiseman-auto-score
```

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `8000` | 服务监听端口 |
| `SESSION_TTL_SECONDS` | `1800` | 服务端内存会话空闲超时时间（秒） |
| `SESSION_CLEANUP_INTERVAL` | `60` | 过期会话后台清理周期（秒） |
| `UPSTREAM_TIMEOUT` | `30.0` | 请求 Wiseman 上游接口的超时时间（秒） |
| `STATIC_DIR` | `/app/static`（容器内）或 `frontend/dist` | 前端静态资源目录 |

---

## 本地开发与联调

### 1. 后端服务

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements-dev.txt

# 启动后端 API（默认 8000 端口）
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
| `POST` | `/api/auth/login` | 提交 `{username, password}` 登录 Wiseman，返回 `session_token`、用户信息、课程、级别与当前单元列表 |
| `POST` | `/api/auth/logout` | 退出登录并销毁服务端会话与上游 Cookie |
| `GET` | `/api/session/status` | 检查当前会话存活状态、剩余有效期与正在运行的任务 ID |
| `GET` | `/api/courses/lessons` | 获取单元列表，可选 `?level_id=<id>&programme_id=<id>` 切换级别或课程 |
| `POST` | `/api/tasks` | 提交勾选的 `lessons` 与 `config`，启动异步顺序刷分任务，返回 `task_id` |
| `GET` | `/api/tasks/{task_id}` | 获取任务实时汇总状态与历史日志（轮询兜底） |
| `POST` | `/api/tasks/{task_id}/cancel` | 安全取消正在运行的批量任务 |
| `GET` | `/api/tasks/{task_id}/events` | SSE 事件流（`task_started`、`item_waiting`、`item_started`、`item_retry`、`item_succeeded`、`item_failed`、`task_finished`、`task_cancelled`、`task_failed`） |

### 错误码规范

错误响应格式为 `{"error": {"code": "<ERROR_CODE>", "message": "..."}}`：

- `INVALID_CREDENTIALS`：账号或密码错误
- `RATE_LIMITED`：触发 Wiseman 速率限制
- `DUPLICATE_LOGIN`：账号在其他设备登录导致当前会话被踢出
- `SESSION_EXPIRED`：会话超时或失效
- `SYSTEM_MAINTENANCE`：Wiseman 平台维护中
- `UPSTREAM_ERROR`：上游接口网络或服务异常
- `TASK_CONFLICT`：当前会话已有任务在执行中
- `VALIDATION_ERROR` / `NOT_FOUND`：参数校验失败或资源不存在
