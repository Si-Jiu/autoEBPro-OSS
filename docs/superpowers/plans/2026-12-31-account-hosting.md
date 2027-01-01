# 账号托管 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为已登录用户提供可选的账号托管：后台按环境变量 cron 计划（默认每周日 00:00）自动补交所有等级的未完成作业，分数在用户设置范围内随机，并提供管理面板与凭证失效恢复。

**Architecture:** 新增 `hosting_schedule.py`（cron 计算）、`hosting_store.py`（SQLite + Fernet 加密存储）、`hosting_service.py`（调度器与独立托管轮次）。交互式登录会话与托管记录同步最新凭证；`main.py` 暴露 `/api/hosting*` 接口；前端新增托管管理面板。所有托管凭证不属于 API 响应或日志。

**Tech Stack:** Python 3.12 / FastAPI / httpx / SQLite (`sqlite3`) / `cryptography` (Fernet) / `croniter`；React 19 / TypeScript / MDUI。

**Spec:** `docs/superpowers/specs/2026-12-31-account-hosting-design.md`

## Global Constraints

- 不保存账号密码；凭证以 Fernet 加密存储在 SQLite，密钥来自 `HOSTING_ENCRYPTION_KEY`，未配置时在数据目录生成 `hosting.key`（权限 0600）。
- 定时只来自环境变量：`HOSTING_SCHEDULE` 默认 `0 0 * * 0`（每周日 00:00），`HOSTING_TIMEZONE` 默认 `Asia/Hong_Kong`；API 不接受定时字段，管理面板只读展示。
- `HostingUpdateRequest` 禁止额外字段（`extra="forbid"`），只接受 `{enabled, score_min, score_max}`，校验 `0 <= score_min <= score_max <= 100`。
- 托管轮次遍历 EB 课程全部等级与全部分区（`main` / `extended_speaking` / `extended_writing` 等），只提交 `selectable` 且 `status in ("new", "incomplete")` 的作业；每个作业独立 `random.randint(score_min, score_max)`，`lesson_status="completed"`。
- 默认单元间随机延时 1–3 秒、重试 2 次、全局并发上限 1（`HOSTING_MAX_CONCURRENCY`）、调度扫描周期 30 秒（`HOSTING_SCHEDULER_INTERVAL`）。
- `SESSION_EXPIRED` / 旧版会话失效立即标记 `needs_reauth`；`SYSTEM_MAINTENANCE` 与 `DUPLICATE_LOGIN` 只让本轮失败并保留凭证。
- 任意成功登录同步托管凭证并清除 `reauth_required`（不自动恢复暂停记录）；托管账号交互式登出跳过上游 `logout`；托管账号的刷新令牌轮换回写托管记录。
- 后端验证命令：`PYTHONPATH=backend pytest backend/tests -v`；前端验证命令：`cd frontend && npm run build`。

## Review Focus

- 托管账号退出登录不能注销上游刷新令牌/Cookie，否则下次托管轮次会失败；非托管账号登出行为必须保持不变。
- 用户重新登录（包括 `needs_reauth` 恢复）必须覆盖旧凭证，同时不能自动开启用户主动暂停的托管。
- 交互式会话刷新令牌或托管轮次轮换令牌后，另一侧不能继续使用过期令牌；最新凭证必须加密回写。
- 环境变量 cron/时区变更重启后生效；默认计划是 `Asia/Hong_Kong` 每周日 00:00，且首次开启/暂停恢复排到下一个计划时刻而不是立刻运行（“立即执行”除外）。
- 分数范围边界（`min == max`、0 与 100）可用，`min > max` 被拒绝；并发运行返回 409；任何 API 响应、运行记录、数据库明文中都不出现凭证内容。

---

### Task 1: Cron 计划与配置

**Files:**
- Modify: `backend/requirements.txt`
- Modify: `backend/app/config.py`
- Create: `backend/app/hosting_schedule.py`
- Create: `backend/tests/test_hosting_schedule.py`

**Interfaces:**
- Produces:
  - `validate_schedule(expr: str, tz_name: str) -> None`（非法 cron 或时区抛 `ValueError`）
  - `next_occurrence(expr: str, tz_name: str, after: datetime) -> datetime`（返回 UTC aware datetime，严格晚于 `after`）
  - `to_iso(dt: datetime) -> str`（UTC ISO 8601）
  - `from_iso(value: str) -> datetime`（UTC aware datetime）
  - `Settings` 新增字段：`hosting_db_path: Path`、`hosting_encryption_key: str | None`、`hosting_scheduler_interval: float`、`hosting_max_concurrency: int`、`hosting_schedule: str`、`hosting_timezone: str`。

- [ ] **Step 1: Write failing schedule tests**

`backend/tests/test_hosting_schedule.py`:

```python
from datetime import datetime, timezone

import pytest

from app.hosting_schedule import (
    from_iso, next_occurrence, to_iso, validate_schedule,
)


def test_default_sunday_midnight_hong_kong_is_saturday_16_utc():
    after = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
    nxt = next_occurrence("0 0 * * 0", "Asia/Hong_Kong", after)
    assert to_iso(nxt) == "2027-01-02T16:00:00+00:00"


def test_custom_weekday_morning_schedule():
    after = datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc)
    nxt = next_occurrence("30 9 * * 1", "Asia/Hong_Kong", after)
    assert to_iso(nxt) == "2027-01-04T01:30:00+00:00"


def test_invalid_cron_or_timezone_rejected():
    with pytest.raises(ValueError):
        validate_schedule("not a cron", "Asia/Hong_Kong")
    with pytest.raises(ValueError):
        validate_schedule("0 0 * * 0", "Not/AZone")


def test_iso_round_trip():
    value = "2027-01-02T16:00:00+00:00"
    assert to_iso(from_iso(value)) == value
```

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_schedule.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.hosting_schedule'`.

- [ ] **Step 3: Add dependencies and implement schedule + settings**

Add to `backend/requirements.txt`:
```
cryptography>=42.0.0,<47.0.0
croniter>=2.0.0,<7.0.0
```

Implement `backend/app/hosting_schedule.py` using `zoneinfo.ZoneInfo` and `croniter.croniter(expr, local_after).get_next(datetime)`. `validate_schedule` must validate both timezone (`ZoneInfo` raises `ZoneInfoNotFoundError`) and `croniter.is_valid(expr)` and raise `ValueError` with a clear message. `next_occurrence` normalizes naive datetimes to UTC before converting to local timezone; result converted back to UTC. `to_iso`/`from_iso` enforce UTC.

In `backend/app/config.py` add helper `_default_hosting_db_path()` returning `Path(os.getenv("HOSTING_DB_PATH"))` if set, else `/app/data/hosting.db` when `/app` exists, else `Path("data/hosting.db")`; add the six `Settings` fields with env defaults from Global Constraints. Empty `HOSTING_ENCRYPTION_KEY` becomes `None`.

- [ ] **Step 4: Run tests to verify pass**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_schedule.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add backend/requirements.txt backend/app/config.py backend/app/hosting_schedule.py backend/tests/test_hosting_schedule.py
git commit -m "feat: add hosting schedule helpers and config"
```

---

### Task 2: SQLite 存储与凭证加密

**Files:**
- Create: `backend/app/hosting_store.py`
- Create: `backend/tests/test_hosting_store.py`

**Interfaces:**
- Produces:
  - `normalize_account_key(username: str) -> str`（`username.strip().lower()`）
  - dataclass `HostedAccountRecord` 字段：`id, account_key, username, display_name, enabled, reauth_required, score_min, score_max, next_run_at, last_run_at, last_run_status, last_run_message, last_run_total, last_run_succeeded, last_run_failed, last_run_skipped, credential_ciphertext, running_run_id, created_at, updated_at`（时间与可空字段默认 `None`，计数字段默认 `0`，字符串默认 `""`）
  - dataclass `HostedRunRecord` 字段：`id, account_id, started_at, finished_at, status, total, succeeded, failed, skipped, message`（`finished_at` 默认 `None`，计数默认 `0`，`message` 默认 `""`）
  - `class HostingStore`:
    - `__init__(self, db_path: Path | str, *, encryption_key: str | None = None) -> None`
    - `encrypt_json(self, payload: dict[str, Any]) -> str`
    - `decrypt_json(self, ciphertext: str) -> dict[str, Any]`
    - `get_account(self, account_key: str) -> HostedAccountRecord | None`
    - `list_accounts(self) -> list[HostedAccountRecord]`
    - `list_due_accounts(self, now_iso: str) -> list[HostedAccountRecord]`（`enabled=1 AND reauth_required=0 AND running_run_id IS NULL AND next_run_at IS NOT NULL AND next_run_at <= now_iso`，按 `next_run_at` 升序）
    - `save_account(self, record: HostedAccountRecord) -> None`（按 `account_key` upsert，更新时保留原 `id` 与 `created_at`）
    - `delete_account(self, account_key: str) -> bool`（同时删除该账号 runs）
    - `create_run(self, run: HostedRunRecord) -> None`
    - `get_run(self, run_id: str) -> HostedRunRecord | None`
    - `finish_run(self, run: HostedRunRecord) -> None`
    - `list_runs(self, account_id: str, limit: int = 20) -> list[HostedRunRecord]`（按 `started_at DESC`）
    - `delete_runs(self, account_id: str) -> None`

- [ ] **Step 1: Write failing store tests**

`backend/tests/test_hosting_store.py` covering:
- save/get account and list_due filters (disabled, reauth, running, future excluded).
- Fernet round-trip: `encrypt_json({"refresh_token": "secret-rt"})` does not contain `secret-rt`; `decrypt_json` restores dict; reading raw SQLite file bytes does not contain `secret-rt`.
- reopening store with same DB path decrypts existing credential; generated `hosting.key` exists next to DB with mode `0o600`.
- deleting account removes its runs; `list_runs` limit 20 ordering.
- updating existing account preserves original `id` and `created_at`.

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_store.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `HostingStore`**

Use `sqlite3` with WAL mode, `busy_timeout=5000`, schema created in `__init__` for tables `hosted_accounts` and `hosted_runs` (columns matching dataclasses; foreign key `account_id REFERENCES hosted_accounts(id) ON DELETE CASCADE`). Use a fresh connection per method (context manager) to stay simple. `encrypt_json`/`decrypt_json` use `cryptography.fernet.Fernet`. Key resolution: provided `encryption_key` (strip whitespace; invalid key raises `ValueError`) else load/read `db_path.parent / "hosting.key"`, generating via `Fernet.generate_key()` with `os.chmod(..., 0o600)` on first creation. Timestamps stored as provided strings.

- [ ] **Step 4: Run tests to verify pass**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_store.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add backend/app/hosting_store.py backend/tests/test_hosting_store.py
git commit -m "feat: add encrypted SQLite hosting store"
```

---

### Task 3: WisemanClient 凭证导出/恢复与令牌监听

**Files:**
- Modify: `backend/app/wiseman_client.py`
- Test: `backend/tests/test_wiseman_client.py`

**Interfaces:**
- Produces on `WisemanClient`:
  - `export_session_state(self, *, user_id: str, programme: ProgrammeInfo | None) -> dict[str, Any]`
    - portal: `{"version": 1, "is_legacy": False, "refresh_token": str, "portal_base": str, "lms_base_url": str, "user_id": str, "programme": programme.model_dump() | None}`；无刷新令牌时抛 `WisemanError(ErrorCode.SESSION_EXPIRED, ..., http_status=401)`。
    - legacy: `{"version": 1, "is_legacy": True, "cookies": list[dict], "portal_base": str, "lms_base_url": str, "user_id": str, "programme": ...}`，cookie 项含 `name, value, domain, path, secure`。
  - `restore_session_state(self, state: dict[str, Any]) -> None`（恢复 `is_legacy`、基地址、刷新令牌或 cookie，清空 access token，重置 `_level_activated = False`）
  - `async def refresh_access_token(self) -> None`（调用现有 `_refresh_access_token`）
  - `set_token_listener(self, listener: Callable[[], None] | None) -> None`（`_store_tokens` 末尾调用 listener）
  - 常量 `PORTAL_BASE`、`DEFAULT_LMS_BASE` 已存在可复用。

- [ ] **Step 1: Write failing client tests**

Add tests in `backend/tests/test_wiseman_client.py`:
1. `test_export_and_restore_portal_session_refreshes_and_notifies_listener`: use MockTransport for `/api/user/auth/refresh` returning new `accessToken="at-2", refreshToken="rt-2"` and assert request JSON `{"refreshToken": "rt-1"}`; restore state `{"refresh_token": "rt-1", ...}`, call `refresh_access_token()`, assert client `_refresh_token == "rt-2"` and listener called once.
2. `test_export_portal_session_without_refresh_token_raises_session_expired`.
3. `test_export_and_restore_legacy_cookies`: create client with cookies set, export with `user_id=""`, restore into second client, assert second client `_http.cookies.get("JSESSIONID") == "abc"` and `is_legacy is True`.

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH=backend pytest backend/tests/test_wiseman_client.py -k "session_state or legacy_cookies" -v`
Expected: FAIL with `AttributeError` / missing methods.

- [ ] **Step 3: Implement export/restore/refresh/listener**

In `WisemanClient.__init__` initialize `self._token_listener: Callable[[], None] | None = None`. Implement methods per Interfaces. For legacy cookies export iterate `self._http.cookies.jar`; restore via `self._http.cookies.set(name, value, domain=domain, path=path or "/")`. `_store_tokens` invokes listener at the end after setting tokens. Import `ProgrammeInfo` for typing only if needed (kwargs are plain dict/model; handle `programme` via `model_dump()` in caller or method). `export_session_state` expects `ProgrammeInfo | None` and serializes with `.model_dump()`. `restore_session_state` reads values defensively; reject non-dict/missing version with `ValueError`.

- [ ] **Step 4: Run tests to verify pass**

Run: `PYTHONPATH=backend pytest backend/tests/test_wiseman_client.py -v`
Expected: all existing + 3 new tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/app/wiseman_client.py backend/tests/test_wiseman_client.py
git commit -m "feat: support exporting and restoring client session state"
```

---

### Task 4: 托管模型、错误码与执行服务

**Files:**
- Modify: `backend/app/errors.py`
- Modify: `backend/app/models.py`
- Create: `backend/app/hosting_service.py`
- Create: `backend/tests/test_hosting_service.py`

**Interfaces:**
- `ErrorCode` adds `HOSTING_DISABLED`, `HOSTING_CONFLICT`, `HOSTING_NOT_FOUND`, `HOSTING_REAUTH_REQUIRED`.
- `models.py` adds:
  - `HostingUpdateRequest` (`extra="forbid"`, `enabled: bool`, `score_min: int`, `score_max: int`, validator `score_min <= score_max`)
  - `HostingRunCounts` (`total, succeeded, failed, skipped: int`)
  - `HostingRunView` (`id, started_at, finished_at: str | None, status, total, succeeded, failed, skipped, message`)
  - `HostingAccountView` (`enabled, status: Literal["paused","needs_reauth","running","idle"], reauth_required, score_min, score_max, schedule, timezone, next_run_at, last_run_at, last_run_status, last_run_message, last_run_counts: HostingRunCounts | None, runs: list[HostingRunView]`)
  - `HostingStatusResponse` (`hosting: HostingAccountView | None`)
- `hosting_service.py` produces:
  - `select_hosted_programme(programmes: list[ProgrammeInfo], active_programme_id: str | None) -> ProgrammeInfo | None`: prefer `slug.lower() == "eb"` with `launch_url`, else active programme with launch URL, else first launchable.
  - `class HostingService`:
    - `__init__(self, *, store: HostingStore, client_factory: Callable[[], WisemanClient], schedule: str = settings.hosting_schedule, timezone: str = settings.hosting_timezone, scheduler_interval: float = settings.hosting_scheduler_interval, max_concurrency: int = settings.hosting_max_concurrency, delay_range: tuple[float, float] = (1.0, 3.0), retry_backoff_sec: float = 2.0, max_retries: int = 2, now: Callable[[], datetime] | None = None)`
    - `async def start(self) -> None`
    - `async def shutdown(self) -> None`
    - `def wake(self) -> None`
    - `def has_account(self, username: str) -> bool`
    - `def lock_for(self, account_key: str) -> asyncio.Lock`
    - `def get_hosting(self, ctx: SessionContext) -> HostingAccountView | None`
    - `async def update_hosting(self, ctx: SessionContext, payload: HostingUpdateRequest) -> HostingAccountView`
    - `async def on_login(self, ctx: SessionContext) -> None`
    - `async def run_now(self, ctx: SessionContext) -> HostingAccountView`
    - `async def delete_hosting(self, ctx: SessionContext) -> None`
    - `async def run_account(self, account_key: str) -> HostedRunRecord | None`
  - Status derivation: `enabled=False → paused`; `reauth_required=True → needs_reauth`; `running_run_id is not None → running`; else `idle`.
  - `PUT` behavior: first create captures credential via `ctx.client.export_session_state(user_id=ctx.user.id, programme=select_hosted_programme(...))`; enabled=true sets `next_run_at = to_iso(next_occurrence(schedule, timezone, now))`; enabled=false stores `next_run_at=None`; reauth_required with valid ctx recaptures credential and clears flag; toggling disabled→enabled recomputes next occurrence; updating only score range keeps existing `next_run_at`. Reject invalid range via model (FastAPI 422) and `HOSTING_REAUTH_REQUIRED` only for run-now when reauth.
  - `on_login`: if record exists, always overwrite credential and clear `reauth_required`; if enabled and was reauth recompute next occurrence; if enabled and healthy keep existing `next_run_at` (compute only if `None`); if paused keep `next_run_at=None`; attach token sync listener and shared `ctx.lock = lock_for(key)`.
  - `update_hosting` also attaches token sync listener/shared lock. Listener closure re-exports current client state and updates stored credential for existing records (including paused), preserving programme selection helper.
  - `run_now`: missing → `HOSTING_NOT_FOUND` 404; disabled → `HOSTING_DISABLED` 400; reauth → `HOSTING_REAUTH_REQUIRED` 409; `running_run_id` → `HOSTING_CONFLICT` 409; otherwise `next_run_at=to_iso(now)` and wake.
  - `delete_hosting`: missing → `HOSTING_NOT_FOUND` 404; cancel active round and await; delete runs + account.

- [ ] **Step 1: Write failing service tests**

Create `backend/tests/test_hosting_service.py` with a `FakeHostingClient` implementing `restore_session_state`, `refresh_access_token`, `launch_programme`, `fetch_levels`, `select_level`, `fetch_lessons`, `submit_lesson_score`, `export_session_state`, `set_token_listener`, `aclose`. Tests (use `HostingStore(tmp_path/"h.db")`, `delay_range=(0,0)`, `retry_backoff_sec=0`, `now=lambda: fixed_now`):
1. `test_round_submits_only_incomplete_lessons_across_all_levels_and_sections`: levels `lvl3/lvl4`; lessons include `new`, `incomplete`, `completed`, `locked`, extended section; submit list should contain only selectable new/incomplete (deduped), each submitted score within `[score_min, score_max]`, status `completed`; run record counts `succeeded`.
2. `test_round_marks_needs_reauth_on_session_expired_and_stops`: first submit raises `SESSION_EXPIRED` after one target; run status `needs_reauth`, record `reauth_required=True`, remaining targets skipped, credential preserved.
3. `test_round_keeps_credential_on_duplicate_login_and_system_maintenance`: separate cases; run failed, `reauth_required` stays False, `next_run_at` set to next schedule occurrence.
4. `test_round_retries_retryable_error_then_succeeds` and persistent failure counts failed but continues next target.
5. `test_first_enable_schedules_next_sunday_and_only_range_update_keeps_next_run`: `next_run_at == to_iso(next_occurrence(...))`; second PUT with different min/max keeps same value.
6. `test_reauth_cleared_by_login_does_not_resume_paused_but_resumes_enabled`: paused record stays paused with `next_run_at is None`; enabled reauth record gets future next run and clears flag.
7. `test_token_rotation_from_interactive_session_syncs_stored_credential`: invoke token listener after changing fake refresh token; decrypt stored credential matches new token.
8. `test_run_now_conflicts_and_delete_cancels_active_round`: use slow fake submit with Event; run_now while running → 409 `HOSTING_CONFLICT`; delete cancels task and removes account/runs; credential ciphertext never in `HostingAccountView.model_dump_json()`.
9. `test_start_rejects_invalid_schedule_config`: `HostingService(..., schedule="bad")` + `await start()` raises `ValueError` without leaving a scheduler task running.

Use helper to construct `SessionContext` without registering manager (direct dataclass) with fake client, user, programme, levels.

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_service.py -v`
Expected: FAIL from missing module/models.

- [ ] **Step 3: Implement models, errors, `HostingService`**

Implement per Interfaces and spec:
- `start()` validates schedule (`validate_schedule`; invalid config raises `ValueError` at startup), reconciles store: interrupted `running_run_id` → mark run failed with message `"服务重启中断"`, clear `running_run_id`; for enabled non-reauth records if `next_run_at is None` or `from_iso(next_run_at) > now` set to `to_iso(next_occurrence(...))` (past/due values preserved for catch-up); create scheduler loop task.
- Scheduler loop: tick every `scheduler_interval` or immediate on wake; `tick` gets `store.list_due_accounts(to_iso(now))`, launches `asyncio.create_task(self.run_account(key))` while active rounds `< max_concurrency`; retains task map; clears wake event; `shutdown` cancels loop + active tasks and awaits them.
- `run_account`: guard eligibility, create run record `status="running"`, set `running_run_id`, save. Decrypt state, create `client_factory()`, restore state; extract programme from state (`ProgrammeInfo(**state["programme"])` if dict else None). Acquire `lock_for(key)` around refresh (portal only), launch (portal only), each level select+fetch, and each submission. Legacy skips refresh/launch. Fetch all levels; collect targets filtering as Global Constraints; dedupe `(level_id, lesson_id)`. Process sequentially with inter-item delay `random.uniform(*delay_range)` (skip before first), per-item `random.randint(score_min, score_max)`, `lesson_status="completed"`, retries up to `max_retries` with `retry_backoff_sec * 2**(attempt-1)` for `exc.retryable` non-fatal errors; `SESSION_EXPIRED` aborts reauth; `SYSTEM_MAINTENANCE` / `DUPLICATE_LOGIN` abort failed; other errors count failed and continue. On abort, remaining unprocessed targets add to skipped. Update run record `completed`/`failed`/`needs_reauth`/`cancelled` with exact messages: success `"本轮完成：成功 {s}，失败 {f}，跳过 {k}"`, reauth `"登录凭证已失效，需要重新验证"`, maintenance `"平台维护中，本轮已中止"`, duplicate `"账号在其他设备登录，本轮已中止"`, cancelled `"托管轮次已取消"`, unexpected `"本轮执行异常：{code}"`. On finish, try re-export credential and update ciphertext (catch export errors and keep old); update account `running_run_id=None`, `last_run_at`, last status/message/counts; set `reauth_required=True` and `next_run_at=None` for reauth; else if enabled set `next_run_at=to_iso(next_occurrence(..., now))`; if disabled keep `None`; save only if record still exists. Always `await client.aclose()` in finally. Handle `asyncio.CancelledError`: finish run as cancelled, clear `running_run_id` if record exists, re-raise.
- `get_hosting` builds `HostingAccountView` with `store.list_runs(record.id, 20)`, schedule/timezone read-only, `last_run_counts` only when `last_run_at` non-null.

- [ ] **Step 4: Run tests to verify pass**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_service.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add backend/app/errors.py backend/app/models.py backend/app/hosting_service.py backend/tests/test_hosting_service.py
git commit -m "feat: add hosting scheduler and execution service"
```

---

### Task 5: API 集成、登录/登出钩子

**Files:**
- Modify: `backend/app/session_store.py`
- Modify: `backend/app/main.py`
- Modify: `.gitignore`
- Create: `backend/tests/test_hosting_api.py`

**Interfaces:**
- `SessionManager` adds `get_session_optional(self, token: str | None) -> SessionContext | None`（仅当 token 存在且未过期时返回对象，不抛错、不 touch TTL 或返回过期对象可清理；简化：返回存在的未过期会话或 `None`）。
- `create_app(..., hosting_service: HostingService | None = None)`：未传入时用 `settings` 构造 `HostingStore(settings.hosting_db_path, encryption_key=settings.hosting_encryption_key)` 与 `HostingService(store=..., client_factory=client_factory)`；保存 `app.state.hosting_service`。lifespan 启动 `hosting_service.start()`，关闭时 `await hosting_service.shutdown()`（在 `manager.shutdown()` 之前）。
- 路由：
  - `GET /api/hosting` → `HostingStatusResponse(hosting=hosting_service.get_hosting(ctx))`
  - `PUT /api/hosting` body `HostingUpdateRequest` → `HostingStatusResponse`
  - `POST /api/hosting/run-now` → `HostingStatusResponse`
  - `DELETE /api/hosting` → `{"ok": True}`
- `register_login_result` becomes `async def` and awaits `hosting_service.on_login(ctx)` after `manager.create_session(...)`; both `/api/auth/login` and `/api/auth/browser/{session_id}/complete` await it.
- Logout: look up ctx via `get_session_optional`; `call_upstream_logout = not (ctx and hosting_service.has_account(ctx.user.username))`; pass to `destroy_session`.

- [ ] **Step 1: Write failing API tests**

`backend/tests/test_hosting_api.py` uses temp `HostingStore` + real `HostingService` with fake `client_factory`/fake VNC copied from `test_api.py`-style, injected into `create_app`. Tests:
1. `test_enable_update_get_and_no_credentials_or_schedule_edit`: login -> GET `hosting is None`; PUT `{enabled: true, score_min: 70, score_max: 90}` -> 200 status `idle`, `next_run_at` set, `schedule == "0 0 * * 0"`, `timezone == "Asia/Hong_Kong"`; boundary PUT `{score_min: 100, score_max: 100}` and `{score_min: 0, score_max: 100}` both 200; response/`json.dumps` does not contain `"refresh"`/`"credential"`; PUT extra `interval_minutes` -> 422; PUT `score_min=95, score_max=90` -> 422; GET reflects last valid range.
2. `test_account_isolation`: login user A enable; login user B GET null; B DELETE -> 404 `HOSTING_NOT_FOUND`; B run-now -> 404.
3. `test_logout_keeps_upstream_credential_for_hosted_account_only`: user A hosted logs out -> upstream `logged_out is False` and client closed; user B unhosted logs out -> `logged_out is True`.
4. `test_login_overwrites_credential_clears_reauth_and_does_not_unpause`: enable A, force store record `reauth_required=True`, `next_run_at=None`; login A again -> stored decrypted credential equals fresh client export, reauth false, next_run_at is future; pause via PUT enabled false; login A -> still disabled/paused and `next_run_at is None`.
5. `test_run_now_conflict_and_delete`: set record `running_run_id="r1"` via store, POST run-now -> 409 `HOSTING_CONFLICT`; clear and set `reauth_required=True` -> 409 `HOSTING_REAUTH_REQUIRED`; restore idle -> run-now 200; DELETE -> `{ok: true}`, GET null.
6. `test_put_while_reauth_recaptures_current_session_credential`: set reauth true; PUT enabled true -> reauth false and next_run_at future.
7. `test_default_endpoint_over_hosting_does_not_expose_tokens`: login response/GET sanity (optional covered in 1).

- [ ] **Step 2: Run tests to verify failure**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_api.py -v`
Expected: FAIL with 404 for `/api/hosting`.

- [ ] **Step 3: Implement API and hooks**

Modify `session_store.py` for `get_session_optional`; `main.py` for host service construction, lifespan, register_login_result, logout and four routes. Add `data/` to `.gitignore` so default local DB/key from tests/dev are ignored. Ensure `HostingService` errors use `WisemanError` with `ErrorCode` codes and documented HTTP statuses. Do not log credential material.

- [ ] **Step 4: Run tests to verify pass**

Run: `PYTHONPATH=backend pytest backend/tests/test_hosting_api.py backend/tests/test_api.py -v`
Expected: all pass, including existing login/SSE tests.

- [ ] **Step 5: Commit**

```bash
git add backend/app/session_store.py backend/app/main.py backend/tests/test_hosting_api.py .gitignore
git commit -m "feat: add hosting API endpoints and login lifecycle hooks"
```

---

### Task 6: 前端托管管理面板

**Files:**
- Modify: `frontend/src/types.ts`
- Modify: `frontend/src/api.ts`
- Create: `frontend/src/components/HostingPanel.tsx`
- Modify: `frontend/src/components/HeaderBar.tsx`
- Modify: `frontend/src/App.tsx`

**Interfaces:**
- `types.ts` adds `HostingRun`, `HostingRunCounts`, `HostingAccount`, `HostingStatusResponse`, `HostingUpdate` matching backend view fields exactly.
- `api.ts` adds `getHosting(token)`, `updateHosting(token, payload)`, `runHostingNow(token)`, `deleteHosting(token)`; error messages for `HOSTING_DISABLED`, `HOSTING_CONFLICT`, `HOSTING_NOT_FOUND`, `HOSTING_REAUTH_REQUIRED`.
- `HeaderBar` new props: `view: "score" | "hosting"`, `onViewChange: (view: "score" | "hosting") => void`; render a segmented/button switch “手动刷分” / “账号托管”.
- `HostingPanel` props: `{ sessionToken: string; onSessionExpired: (message: string) => void; onRelogin: () => void }`.

- [ ] **Step 1: Add types and API client functions**

Add interfaces and four functions in `frontend/src/api.ts` using `requestJson` with `X-Session-Token`; `updateHosting` PUT JSON body `{enabled, score_min, score_max}`; `runHostingNow` POST; `deleteHosting` DELETE. Update `ERROR_MESSAGES`:
```
HOSTING_DISABLED: "账号托管当前不可用，请检查服务端配置",
HOSTING_CONFLICT: "托管任务正在执行中，请稍后再试",
HOSTING_NOT_FOUND: "当前账号尚未开启账号托管",
HOSTING_REAUTH_REQUIRED: "登录凭证已失效，请重新登录后恢复托管",
```

- [ ] **Step 2: Build `HostingPanel` component**

Implement MDUI card-based panel following `ScoreConfigPanel` style:
- On mount/session change call `getHosting`; handle `ApiError` `SESSION_EXPIRED` via `onSessionExpired(formatApiError(err))`, other errors show inline.
- State: `hosting: HostingAccount | null`, `enabled`, `scoreMin=85`, `scoreMax=100`, `loading`, `saving`, `error`, `notice`.
- Show loading text, error alert, status card (`paused` 已暂停 / `needs_reauth` 需重新验证 / `running` 执行中 / `idle` 已启用 / 未开启), last run summary and `runs` list (time, status, counts, message). Format timestamps with `new Date(value).toLocaleString()`.
- Read-only schedule line: `执行计划：{schedule}（{timezone}）` plus next run time; no editable interval/schedule inputs.
- Score range inputs using `MduiTextField` type number min 0 max 100; validate client-side `0 <= min <= max <= 100` before request and show message.
- Actions: 「保存设置」 → `updateHosting(token, {enabled, score_min, score_max})`; toggle button 「暂停托管」/「开启托管」 → same PUT with flipped enabled; 「立即执行」 → `runHostingNow`; 「取消托管」 → `window.confirm` then `deleteHosting`, reset state to null. After each successful response update `hosting` and form values (`notice` message).
- If `hosting?.status === "needs_reauth"` show alert with button 「重新登录并恢复托管」 calling `onRelogin`; note that if current session is still valid, saving settings also refreshes credential.
- Disable conflicting actions while `hosting?.status === "running"` or saving.
- Include explanatory text: 只补未完成作业、覆盖所有等级与分区、不保存密码、登录失效暂停等待重新验证、登录后自动恢复。

- [ ] **Step 3: Wire view switch in `HeaderBar` and `App`**

`App.tsx`: add `const [view, setView] = useState<"score" | "hosting">("score")`; reset to `"score"` in `clearSessionState`; pass `view`/`onViewChange` to `HeaderBar`; in `<main>` render `<HostingPanel sessionToken={sessionToken} onSessionExpired={(m) => clearSessionState(m)} onRelogin={() => clearSessionState("请重新登录以恢复托管")} />` when `view === "hosting"`, else existing score grid. Ensure no unused variables under `noUnusedLocals`.

- [ ] **Step 4: Build frontend to verify types**

Run: `cd frontend && npm run build`
Expected: exit code 0, no TypeScript errors.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/types.ts frontend/src/api.ts frontend/src/components/HostingPanel.tsx frontend/src/components/HeaderBar.tsx frontend/src/App.tsx
git commit -m "feat: add hosting management panel"
```

---

### Task 7: Docker、文档与全量验证

**Files:**
- Modify: `Dockerfile`
- Modify: `docker-compose.yml`
- Modify: `README.md`

**Interfaces:**
- Docker 持久化卷挂载 `/app/data`，环境变量 `HOSTING_DB_PATH=/app/data/hosting.db`、`HOSTING_ENCRYPTION_KEY`、`HOSTING_SCHEDULER_INTERVAL`、`HOSTING_MAX_CONCURRENCY`、`HOSTING_SCHEDULE`、`HOSTING_TIMEZONE` 透传与默认值。

- [ ] **Step 1: Update Docker packaging**

`Dockerfile`: `ENV` add `HOSTING_DB_PATH=/app/data/hosting.db`; create `/app/data` in runtime stage and ensure `appuser` owns it (before/with chown). `docker-compose.yml`: add `volumes: - hosting-data:/app/data` under service, add env entries with defaults from Global Constraints (`HOSTING_ENCRYPTION_KEY: "${HOSTING_ENCRYPTION_KEY:-}"`), declare top-level `volumes: hosting-data:`.

- [ ] **Step 2: Update README**

Add 账号托管 feature description, env table rows for all hosting variables, API table rows for `GET/PUT/DELETE /api/hosting` and `POST /api/hosting/run-now`, new error codes, explanation of default schedule (`0 0 * * 0` = 每周日 00:00 Asia/Hong_Kong), only-incomplete behavior, no password storage, `needs_reauth` recovery by re-login, and note to back up `/app/data` including `hosting.key` (lost key requires re-enabling hosting).

- [ ] **Step 3: Run full backend test suite**

Run: `PYTHONPATH=backend pytest backend/tests -v`
Expected: all tests pass.

- [ ] **Step 4: Run frontend production build**

Run: `cd frontend && npm run build`
Expected: exit code 0.

- [ ] **Step 5: Commit**

```bash
git add Dockerfile docker-compose.yml README.md
git commit -m "docs: document account hosting deployment and usage"
```
