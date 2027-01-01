# 账号托管功能设计

日期：2026-12-31

## 目标与背景

在现有「登录后手动勾选作业、单次批量提交」的基础上，增加可选开启的**账号托管**：

- 用户用 Wiseman 账号登录后，可以进入管理面板开启托管，并设置每次分数的随机范围。
- 开启后，服务端按环境变量配置的统一时间计划自动检查该账号当前 English Builder 课程下**所有等级**的作业，**只提交状态为未完成（`new` / `incomplete`）且可选的作业**；每个作业的分数在用户设置的 `[score_min, score_max]` 内随机，完成状态提交为 `completed`。
- 托管不依赖用户保持页面打开或保持登录；用户退出登录后托管继续运行。
- 用户再次登录后可进入管理面板查看托管状态、上次执行结果，修改分数范围、暂停/恢复、立即执行或取消托管。
- 登录凭证失效时，托管自动暂停并标记「需重新验证」；用户重新完成一次登录验证后自动刷新凭证并恢复托管。

### 用户已确认的取舍

- **登录失效处理**：采用稳妥方案，**不保存账号密码**；只保存加密后的刷新令牌/会话 Cookie 与托管配置。凭证失效时暂停并等待用户重新验证，不尝试无人工自动重新登录。
- **每轮处理范围**：只补未完成作业。已全部完成时不做重复提交，仅在后续周期继续检查。
- **定时与范围设置**：分数范围由用户在管理面板修改；**执行计划不由用户设置**，由服务端环境变量 `HOSTING_SCHEDULE`（5 段 cron 表达式）统一决定，默认 `0 0 * * 0`，即**每周日 00:00**（时区由 `HOSTING_TIMEZONE` 配置，默认 `Asia/Hong_Kong`）；面板仅只读展示下次执行时间与当前计划。

## 非目标

- 不保存明文或可逆密码；不实现自动识别/绕过 Turnstile。
- 不支持托管非 English Builder 的其他课程项目。
- 不改变现有手动刷分流程的筛选与交互语义。
- 不实现跨重启的宿主进程外任务队列（如 Celery/Redis）。
- 不提供独立于 Wiseman 账号的本地用户体系；管理面板沿用现有 Wiseman 登录会话鉴权。

## 现状约束

- `SessionManager` 只维护内存会话，空闲 `SESSION_TTL_SECONDS` 后销毁；登录结束后密码即丢弃。
- 常规账号登录依赖 `Xvfb + x11vnc + Chromium` 完成 Turnstile，无法后台无人值守重新登录。
- `WisemanClient` 持有 `access_token` / `refresh_token` 及 LMS Cookie；刷新令牌轮换后只更新内存。
- `ScoringTask` 绑定 `SessionContext`，当前没有定时调度、持久化存储、管理面板入口。
- 单容器部署（Docker Compose），无外部数据库/缓存服务。

## 方案选择

### 凭证与续期方式（已选定）

1. **不保存密码，加密保存可续期会话（选定）**：常规账号保存刷新令牌（以及恢复所需的最小元数据），旧版账号保存加密 Cookie；每次续期后回写新令牌。失效时标记 `needs_reauth`，用户重新登录即恢复。
2. 加密保存密码并后台重登（放弃）：常规账号仍会被 Turnstile 阻断，且违背项目「不持久化密码」的承诺。

### 托管运行架构（选定）

1. **进程内调度器 + SQLite 持久化 + 独立托管客户端（选定）**：新增 `hosting` 模块，使用 SQLite 存托管配置/加密凭证/运行记录；应用启动时恢复计划任务，后台循环扫描到期账号，为每个账号创建独立 `WisemanClient` 执行一轮。满足单容器部署、重启可恢复、用户退出后继续运行，且不引入新基础设施。
2. 复用现有内存 `SessionContext` 并延长 TTL（放弃）：用户退出/服务重启即中断，无法可靠定时，也会与用户当前会话互相顶掉。
3. 引入 Redis/Celery 等外部队列（放弃）：部署复杂度与当前单容器定位不匹配。

### 令牌续期与凭证恢复细节

- **常规账号**：凭证体保存 `refresh_token`（最新值）、`is_legacy=false`、`user_id`、目标 `ProgrammeInfo`（含 `launch_url`/`source`）等恢复所需字段。每轮开始时新建 `WisemanClient`，显式用刷新令牌换取新的 `access_token`/`refresh_token`，再执行 `launch_programme` 建立 LMS Cookie；轮次结束（包括失败）把轮换后的最新刷新令牌重新加密回写。不依赖持久化 LMS Cookie。
- **旧版 `hkcnp*` 账号**：凭证体保存加密后的 `httpx` Cookie 集合与 `is_legacy=true`；每轮恢复 Cookie，直接访问旧版 LMS。Cookie 失效时同样进入 `needs_reauth`。
- **账号标识**：`account_key` 统一取登录结果中 `UserInfo.username` 的 `strip().lower()`；旧版账号没有 profile username，退回使用登录输入的用户名做同样归一化。登录回调、`PUT /api/hosting` 与调度器都使用这一来源，避免大小写/别名不一致导致找不到托管记录。

### 凭证所有权与并发一致性

一旦某账号存在托管记录，托管凭证存储就是该账号可续期凭证的唯一权威来源，交互式会话与托管轮次必须同步，避免刷新令牌轮换后互相作废：

- **登录总是刷新托管凭证**：任意一次成功登录（正常登录或面板内重新验证）完成后，只要该账号存在托管记录（无论启用还是暂停），都用本次登录得到的最新凭证覆盖密文并清除 `reauth_required`。若记录处于启用状态且此前处于 `needs_reauth`，把 `next_run_at` 按当前计划重算为下一个未来执行时刻并唤醒调度器；若记录原本健康启用则保持原 `next_run_at`；暂停中的记录只同步凭证，不自动恢复运行；已删除的记录不受影响。
- **交互式刷新回写**：已开启托管的账号在交互式会话中发生令牌刷新/轮换时，同步把新凭证回写托管记录；否则托管侧仍持旧令牌。
- **登出不影响托管**：存在托管记录的账号在交互式退出登录时只销毁本地会话，**不调用上游 `logout`**（避免同时注销托管依赖的刷新令牌/Cookie）；没有托管记录的账号保持现有上游登出行为。
- **账号级串行锁**：进程内按 `account_key` 维护共享异步锁，托管轮次的刷新/提交与同一账号交互式会话中的刷新/提交都经过该锁，防止并发轮换令牌或同时提交；交互式只读列表请求不阻塞托管，但涉及刷新凭证的操作参与串行。若仍发生上游 `DUPLICATE_LOGIN`，按上文作为普通轮次失败处理。
- 凭证加密采用 `cryptography` 的 Fernet。密钥优先读取环境变量 `HOSTING_ENCRYPTION_KEY`；未配置时首次启动在数据目录生成 `hosting.key`（权限 0600）并复用。密钥与数据库都位于持久化数据卷；README 说明备份/迁移需要同时保留两者。
- 任何 API 响应、日志与运行记录都不得包含令牌、Cookie、密文或完整凭证体；运行日志只记录作业标题、分数、错误码与汇总。

## 数据模型与持久化

使用 SQLite（标准库 `sqlite3`，启动时建表；WAL 模式），默认路径 `HOSTING_DB_PATH=/app/data/hosting.db`，本地默认 `./data/hosting.db`。数据目录由 Docker 命名卷持久化。

### `hosted_accounts`

| 字段 | 说明 |
| --- | --- |
| `id` | 托管记录 UUID |
| `account_key` | 归一化用户名（`strip().lower()`），唯一；同一 Wiseman 账号只有一条托管记录 |
| `username` / `display_name` | 展示用 |
| `enabled` | 用户是否开启托管（暂停时置 false） |
| `reauth_required` | 凭证是否已失效 |
| `score_min` / `score_max` | 0–100，保证 `min <= max` |
| `next_run_at` / `last_run_at` | UTC ISO 时间（下次执行时间按全局 `HOSTING_SCHEDULE` + `HOSTING_TIMEZONE` 计算后存储，不按账号保存计划） |
| `last_run_status` / `last_run_message` | 上次执行状态与摘要（无敏感信息） |
| `credential_ciphertext` | Fernet 加密的凭证 JSON |
| `running_run_id` | 当前运行中的轮次 ID（用于崩溃恢复与取消） |
| `created_at` / `updated_at` | 时间戳 |

### `hosted_runs`

每次执行的轻量记录：`id`、`account_id`、`started_at`、`finished_at`、`status`（`running`/`completed`/`failed`/`cancelled`/`needs_reauth`）、`total`、`succeeded`、`failed`、`skipped`、`message`。管理面板展示最近若干条（最多 20 条）。

### 状态派生

- `enabled=false` → 已暂停（`paused`）。
- `enabled=true` 且 `reauth_required=true` → 需重新验证（`needs_reauth`）。
- `enabled=true` 且当前有运行中轮次 → 执行中（`running`）。
- 其余 → 已启用/等待下次执行（`idle`）。
- 启动时若发现 `running` 状态残留（进程崩溃），把该轮次标记为 `failed`（「服务重启中断」），清空 `running_run_id`，并把 `next_run_at` 重算为下一个计划时刻。

## 后端架构

新增模块（放在 `backend/app/`）：

- `hosting_store.py`：SQLite 访问层与加密/解密（`HostingStore`）。测试可注入临时数据库路径与密钥。
- `hosting_service.py`：调度循环、托管账号生命周期、每轮执行逻辑（`HostingService`）。
- `hosting_models.py`（或并入 `models.py`）：Pydantic 请求/响应模型。

### 与现有客户端/会话的衔接

- `WisemanClient` 增加导出/恢复会话状态的方法：导出刷新令牌与恢复元数据（常规账号），或导出 Cookie（旧版账号）；恢复时注入凭证。恢复协议不向 API 暴露内部字段。
- 托管执行**不注册**到 `SessionManager`，使用独立的 `WisemanClient` 与执行上下文。现有 `ScoringTask` 的提交流程（随机分数、延时、重试、致命错误分类）抽成可复用执行器或让托管轮次复用其提交循环，避免复制一套 SCORM 逻辑；托管轮次的进度写入 `hosted_runs`，不推送 SSE。
- 同一账号的并发保护：进程内维护按 `account_key` 的异步锁；若该账号当前存在交互式进行中的任务，托管轮次延后跳过（保持到期状态，稍后重试），避免同时向同一账号提交造成冲突。交互式任务与托管共用上游同一账号时若遇到 `DUPLICATE_LOGIN`，托管轮次记为失败并在下个周期重试，不直接清除凭证；连续出现会话失效类错误才转 `needs_reauth`。
- 登录成功入口（`register_login_result` / 登录完成路由及面板内重新验证流程）通知 `HostingService.on_login(...)`，按「凭证所有权与并发一致性」同步最新凭证：存在托管记录即覆盖密文并清除 `reauth_required`；仅当记录原本处于启用状态且此前需要重新验证时，把 `next_run_at` 重算为下一个计划时刻并唤醒调度器。用户主动暂停或删除的托管不会被登录自动重新开启。
- 交互式 `SessionContext` 记录 `account_key`；其客户端在令牌轮换时回调托管存储回写凭证（若存在托管记录），登出路由在托管记录存在时跳过上游 `logout`。

### 每轮执行流程

1. 调度器每 30 秒扫描 `enabled=true AND reauth_required=false AND next_run_at<=now` 的账号，受全局并发上限（`HOSTING_MAX_CONCURRENCY`，默认 1）约束。
2. 为该账号加锁、创建运行记录、解密凭证并创建独立 `WisemanClient`。
3. 常规账号刷新访问令牌并 `launch_programme`；旧版账号恢复 Cookie。随后 `fetch_levels()` 取得该账号 EB 课程下**全部等级**。
4. 遍历每个等级：`select_level(level_id)` → `fetch_lessons(level_id)`（`month=all`），筛出 `selectable && status in ("new","incomplete")`，按 `(level_id, lesson_id)` 去重；覆盖 `main`、`extended_speaking`、`extended_writing` 等全部分区。锁定的 `locked` 作业不提交。
5. 按等级顺序逐个提交：每个作业独立 `random.randint(score_min, score_max)`，`lesson_status="completed"`，沿用现有默认单元间随机延时（1–3 秒）与失败重试（2 次，指数退避）。单个作业非致命失败记录后继续。以下情形**立即**中止本轮并标记 `needs_reauth`：刷新令牌返回 401/失效，或 LMS 返回登录/会话失效页（`SESSION_EXPIRED` 或旧版会话失效）。`SYSTEM_MAINTENANCE` 中止本轮但不标 `needs_reauth`；`DUPLICATE_LOGIN` 中止本轮并保留凭证，下个周期重试（不引入跨轮次计数，也不因一次冲突要求重新验证）。
6. 无论成功与否，回写轮换后的凭证密文（若存在）。更新运行记录汇总、`last_run_at`、`last_run_status/message`；若仍启用且不需要重验证，`next_run_at = next_schedule_time(now)`（按 `HOSTING_SCHEDULE` + `HOSTING_TIMEZONE` 计算下一次计划时刻），否则保持等待恢复。每轮只提交当轮查到的未完成作业，不重复提交已完成作业。
7. 用户暂停托管时：停止后续提交（当前在途请求结束后退出），取消运行中的轮次，保留凭证与配置；恢复（`enabled` 从 false 变 true）时把 `next_run_at` 重算为下一个计划时刻（不立即补跑，需要立即执行可点「立即执行」）。
8. 用户删除托管时：取消运行中的轮次，删除凭证、记录与运行历史；若该账号当前没有交互式会话，尽力调用上游登出清理托管会话。每轮结束后关闭独立 `WisemanClient`。

### 配置项（环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `HOSTING_DB_PATH` | `/app/data/hosting.db`（容器）/ `./data/hosting.db` | SQLite 路径 |
| `HOSTING_ENCRYPTION_KEY` | 自动生成到数据目录 `hosting.key` | Fernet 密钥 |
| `HOSTING_SCHEDULER_INTERVAL` | `30` | 调度扫描周期（秒） |
| `HOSTING_MAX_CONCURRENCY` | `1` | 同时执行的托管轮次上限 |
| `HOSTING_SCHEDULE` | `0 0 * * 0` | 所有托管账号统一的 5 段 cron 执行计划（默认每周日 00:00）；启动时校验表达式合法 |
| `HOSTING_TIMEZONE` | `Asia/Hong_Kong` | 解释 `HOSTING_SCHEDULE` 的 IANA 时区；启动时校验合法 |

执行计划使用 `croniter` 计算下一次触发时间并转为 UTC 存入 `next_run_at`。首次开启托管时按当前计划计算下一个未来时刻；启动时若 `next_run_at` 已过期则保留到期状态让调度器补跑一轮，未过期账号按当前环境变量计划核对/重算 `next_run_at`（环境变量计划变更后重启生效）。Docker Compose 增加持久化卷挂载到 `/app/data`，并透传相关环境变量。

## API 设计

所有接口沿用 `X-Session-Token` 鉴权，且只读写**当前登录账号**对应的托管记录；没有当前会话或无该账号记录时返回 404/空。

- `GET /api/hosting`：返回当前账号的托管配置与状态；未开启过返回 `hosting: null`。包含 `enabled`、`status`、`reauth_required`、`score_min/max`、只读的 `schedule` 与 `timezone`（来自服务端环境变量）、`next_run_at`、`last_run_at`、`last_run_status/message`、`last_run_counts`、最近运行记录。
- `PUT /api/hosting`：请求 `{enabled, score_min, score_max}`。校验 0≤min≤max≤100；不接受定时字段。首次开启或当前处于 `needs_reauth` 时，从当前登录会话导出最新凭证加密保存并清除 `reauth_required`；否则仅更新配置。首次开启或从暂停恢复（`enabled` 变为 true）时把 `next_run_at` 按当前计划重算为下一个计划时刻；已启用状态仅修改范围时保持原 `next_run_at` 不变。返回最新视图。
- `POST /api/hosting/run-now`：将 `next_run_at` 设为当前时间并唤醒调度器；若已有运行中轮次返回 409 `HOSTING_CONFLICT`；未开启/需重验证时返回 400/409。
- `DELETE /api/hosting`：取消运行中轮次并删除托管记录、凭证与历史；返回 `{ok: true}`。

新增错误码：`HOSTING_DISABLED`（托管功能不可用/配置异常）、`HOSTING_CONFLICT`（已有托管轮次运行）、`HOSTING_NOT_FOUND`（当前账号无托管记录）、`HOSTING_REAUTH_REQUIRED`（凭证失效需重新登录）。复用现有参数校验错误。

## 前端设计

- 登录后的主界面顶部增加视图切换（或“账号托管”入口），进入独立的**托管管理面板**，沿用现有 MDUI 卡片/胶囊/表单组件与明暗主题：
  - 顶部状态卡：托管状态（已暂停 / 待执行 / 执行中 / 需重新验证）、下次执行时间、上次执行时间与结果摘要（成功/失败/跳过数量、提示信息）。
  - 配置区：开关（开启/暂停）、最低分/最高分（0–100，保证 min≤max）；执行计划以只读文案展示当前 cron 与时区（默认「每周日 00:00」）以及下次执行时间；「保存设置」「立即执行」「取消托管」操作，取消托管需二次确认。
  - 说明区：只补未完成作业（覆盖所有等级与分区）、不保存密码、登录失效会暂停并需重新验证、重新登录后自动恢复。
  - 最近执行记录列表（时间、状态、成功/失败/跳过）。
- 未开启托管时显示引导与开启按钮；`needs_reauth` 时面板与主界面顶部显示醒目提示，并提供「重新登录并恢复托管」按钮：复用现有 VNC/旧版登录流程完成一次新登录（无需先退出当前会话），成功后用新会话替换当前登录态并触发托管凭证同步与恢复。若当前交互式会话本身仍有效，保存设置（`PUT`）也会用当前会话凭证恢复托管。
- 新 API 客户端函数与类型加入 `api.ts` / `types.ts`；错误码映射补充中文提示。

## 测试计划

- 存储与加密：临时 SQLite 建表、增删改查、唯一账号键、凭证加解密不落明文、API 响应不含密文字段。
- 调度与执行：使用注入的假 `WisemanClient` 验证跨等级汇总未完成作业、跳过 `completed`/`locked`、分数始终落在范围、每作业独立随机、单个失败继续、致命错误中止、`SESSION_EXPIRED` 立即转 `needs_reauth`、`SYSTEM_MAINTENANCE`/`DUPLICATE_LOGIN` 不丢凭证、令牌轮换回写、重启后恢复 `running` 记录。
- 生命周期与凭证同步：开启/更新/暂停/恢复/立即执行/删除的 API 行为与账号隔离（用户 A 不能操作 B 的托管）；首次开启与恢复按计划计算下一次执行时刻、仅改分数范围不改计划时间；执行计划只来自 `HOSTING_SCHEDULE` + `HOSTING_TIMEZONE`（默认每周日 00:00，测试 cron 解析/时区/跨夏令时）；任意登录覆盖启用/暂停账号的凭证并清除 `reauth_required`（暂停不自动恢复；启用账号从需重验证恢复后重算下次计划时刻）；托管账号登出不调用上游登出、非托管账号保持原行为；交互式刷新回写托管凭证；面板重新登录流程可恢复；删除/暂停取消运行中轮次。
- 回归：现有登录、手动任务、SCORM 与解析测试保持通过。
- 运行文档补充：环境变量、数据卷、密钥备份、托管行为与限制说明（README）。

## 关键风险与应对

- **刷新令牌生命周期未知**：仍可能到期，通过 `needs_reauth` + 重新登录自动恢复兜底，不承诺永久无人值守。
- **上游限流/异地登录冲突**：顺序提交、随机延时、失败退避、默认全局并发 1；冲突轮次失败后下周期重试。
- **旧版账号 Cookie 过期**：与常规账号一致进入 `needs_reauth`。
- **数据迁移/密钥丢失**：数据库与密钥同卷；文档明确丢失密钥后需重新开启托管。
