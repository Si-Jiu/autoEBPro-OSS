"""FastAPI application entrypoint, routes, SSE stream, and SPA static serving."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import time
from typing import Callable

from fastapi import Depends, FastAPI, Header, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .diagnostics import log_auth_event
from .errors import ErrorCode, WisemanError
from .hosting_service import HostingService
from .hosting_store import HostingStore
from .models import (
    BrowserStartRequest,
    BrowserStartResponse,
    HostingStatusResponse,
    HostingUpdateRequest,
    LessonsResponse,
    LoginRequest,
    LoginResponse,
    SessionStatusResponse,
    TaskCreateRequest,
    TaskSummaryResponse,
)
from .session_store import SessionContext, SessionManager
from .task_manager import ScoringTask
from .token_guard import TurnstileTokenGuard
from .vnc_login import VncLoginManager
from .wiseman_client import WisemanClient

logger = logging.getLogger(__name__)


def default_client_factory() -> WisemanClient:
    return WisemanClient(timeout=settings.upstream_timeout)


def create_app(
    *,
    session_manager: SessionManager | None = None,
    client_factory: Callable[[], WisemanClient] = default_client_factory,
    static_dir: Path | None = None,
    vnc_login_manager: VncLoginManager | None = None,
    hosting_service: HostingService | None = None,
    turnstile_guard: TurnstileTokenGuard | None = None,
) -> FastAPI:
    manager = session_manager or SessionManager()
    vnc_manager = vnc_login_manager or VncLoginManager()
    token_guard = turnstile_guard or TurnstileTokenGuard()
    resolved_static = static_dir if static_dir is not None else settings.static_dir
    if hosting_service is None:
        hosting_store = HostingStore(
            settings.hosting_db_path,
            encryption_key=settings.hosting_encryption_key,
        )
        hosting_service = HostingService(
            store=hosting_store,
            client_factory=client_factory,
            schedule=settings.hosting_schedule,
            timezone=settings.hosting_timezone,
            scheduler_interval=settings.hosting_scheduler_interval,
            max_concurrency=settings.hosting_max_concurrency,
            is_interactive_busy=manager.has_active_task_for,
            is_interactive_logged_in=manager.has_active_session_for,
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            manager.start_cleanup_loop()
            vnc_manager.start_sweeper()
            await hosting_service.start()
            yield
        finally:
            await vnc_manager.close_all()
            await hosting_service.shutdown()
            await manager.shutdown()

    app = FastAPI(
        title="Wiseman Auto Score API",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.session_manager = manager
    app.state.vnc_login_manager = vnc_manager
    app.state.hosting_service = hosting_service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(WisemanError)
    async def wiseman_error_handler(_: Request, exc: WisemanError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": {"code": exc.code.value, "message": exc.message}},
        )

    def require_session(
        x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
        token: str | None = Query(default=None),
    ) -> SessionContext:
        return manager.get_session(x_session_token or token)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    async def register_login_result(
        client: WisemanClient, result
    ) -> LoginResponse:
        ctx = manager.create_session(
            client=client,
            user=result.user,
            programmes=result.programmes,
            active_programme_id=result.active_programme_id,
            levels=result.levels,
            active_level_id=result.active_level_id,
        )
        try:
            await hosting_service.on_login(ctx)
        except Exception:
            logger.exception(
                "Hosting login sync failed for account %s", ctx.user.username
            )
        return LoginResponse(
            session_token=ctx.token,
            expires_in=ctx.remaining_seconds(),
            user=ctx.user,
            programmes=ctx.programmes,
            active_programme_id=ctx.active_programme_id,
            levels=ctx.levels,
            active_level_id=ctx.active_level_id,
            lessons=result.lessons,
        )

    @app.get("/api/auth/turnstile")
    async def get_turnstile() -> dict:
        client = client_factory()
        try:
            return await client.get_turnstile_config()
        finally:
            await client.aclose()

    @app.post("/api/auth/login", response_model=LoginResponse)
    async def login(payload: LoginRequest) -> LoginResponse:
        started = time.monotonic()
        clean_user = payload.username.strip()
        is_legacy = clean_user.lower().startswith("hkcnp")
        mode = "legacy_http" if is_legacy else "direct_token"
        turnstile_raw = (payload.turnstile_token or "").strip()
        turnstile_error_code = (
            payload.turnstile_error_code.strip()
            if payload.turnstile_error_code
            else None
        )
        if turnstile_raw:
            reserved = await token_guard.reserve(turnstile_raw)
            if not reserved:
                log_auth_event(
                    "login",
                    mode=mode,
                    phase="submit_upstream",
                    outcome="rejected",
                    elapsed_ms=0,
                    error_code=ErrorCode.TURNSTILE_FAILED.value,
                    browser_launch_mode="none",
                    duplicate_submission=True,
                    turnstile_state=payload.turnstile_status,
                    details={"turnstile_error_code": turnstile_error_code},
                )
                raise WisemanError(
                    ErrorCode.TURNSTILE_FAILED,
                    "This verification token has already been submitted; please complete the challenge again",
                    http_status=400,
                )

        log_auth_event(
            "login",
            mode=mode,
            phase="submit_upstream",
            outcome="started",
            browser_launch_mode="none",
            turnstile_state=payload.turnstile_status,
            details={
                "turnstile_present": bool(turnstile_raw),
                "turnstile_error_code": turnstile_error_code,
            },
        )
        client = client_factory()
        try:
            result = await client.login(
                payload.username,
                payload.password,
                payload.turnstile_token,
            )
        except Exception as exc:
            await client.aclose()
            details: dict[str, object] = {
                "turnstile_error_code": turnstile_error_code,
            }
            if isinstance(exc, WisemanError):
                details["upstream_error_code"] = exc.upstream_code
                details["upstream_path"] = exc.upstream_path
                details["http_status"] = exc.http_status
                error_code = exc.code.value
            else:
                details["error_type"] = type(exc).__name__
                error_code = ErrorCode.UPSTREAM_ERROR.value
            log_auth_event(
                "login",
                mode=mode,
                phase="submit_upstream",
                outcome="error",
                elapsed_ms=(time.monotonic() - started) * 1000,
                error_code=error_code,
                browser_launch_mode="none",
                turnstile_state=payload.turnstile_status,
                details=details,
            )
            raise
        log_auth_event(
            "login",
            mode=mode,
            phase="submit_upstream",
            outcome="ok",
            elapsed_ms=(time.monotonic() - started) * 1000,
            browser_launch_mode="none",
            turnstile_state=payload.turnstile_status,
            details={
                "turnstile_present": bool(turnstile_raw),
                "turnstile_error_code": turnstile_error_code,
            },
        )
        return await register_login_result(client, result)

    @app.post(
        "/api/auth/browser/start",
        response_model=BrowserStartResponse,
        response_model_exclude_none=True,
    )
    async def start_browser_login(payload: BrowserStartRequest) -> BrowserStartResponse:
        clean_user = payload.username.strip()
        if not clean_user:
            raise WisemanError(
                ErrorCode.VALIDATION_ERROR,
                "Username is required",
                http_status=400,
            )
        if clean_user.lower().startswith("hkcnp"):
            return BrowserStartResponse(mode="legacy")

        session = await vnc_manager.start_session(clean_user)
        return BrowserStartResponse(
            mode="vnc",
            session_id=session.id,
            ws_path=f"/api/auth/browser/{session.id}/vnc",
            expires_in=session.remaining_seconds,
        )

    @app.post(
        "/api/auth/browser/{session_id}/complete", response_model=LoginResponse
    )
    async def complete_browser_login(session_id: str) -> LoginResponse:
        session = vnc_manager.get(session_id)
        if session is None:
            raise WisemanError(
                ErrorCode.NOT_FOUND,
                "Browser login session not found or expired",
                http_status=404,
            )
        client = client_factory()
        try:
            tokens = await session.wait_for_tokens()
            submit_started = time.monotonic()
            try:
                captured_cookies = getattr(session, "captured_cookies", None)
                if captured_cookies:
                    result = await client.login_with_tokens(
                        session.username, tokens, cookies=captured_cookies
                    )
                else:
                    result = await client.login_with_tokens(session.username, tokens)
            except WisemanError as exc:
                log_auth_event(
                    "login",
                    mode="vnc_native",
                    phase="submit_upstream",
                    outcome="error",
                    elapsed_ms=(time.monotonic() - submit_started) * 1000,
                    error_code=exc.code.value,
                    browser_launch_mode="none",
                    details={
                        "upstream_error_code": exc.upstream_code,
                        "upstream_path": exc.upstream_path,
                        "http_status": exc.http_status,
                    },
                )
                raise
            except Exception as exc:
                log_auth_event(
                    "login",
                    mode="vnc_native",
                    phase="submit_upstream",
                    outcome="error",
                    elapsed_ms=(time.monotonic() - submit_started) * 1000,
                    error_code=ErrorCode.UPSTREAM_ERROR.value,
                    browser_launch_mode="none",
                    details={"error_type": type(exc).__name__},
                )
                raise
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="submit_upstream",
                outcome="ok",
                elapsed_ms=(time.monotonic() - submit_started) * 1000,
                browser_launch_mode="none",
            )
        except Exception:
            await client.aclose()
            await vnc_manager.remove(session_id)
            raise
        await vnc_manager.remove(session_id)
        return await register_login_result(client, result)

    @app.post("/api/auth/browser/{session_id}/cancel")
    async def cancel_browser_login(session_id: str) -> dict[str, bool]:
        await vnc_manager.cancel(session_id)
        return {"ok": True}

    @app.websocket("/api/auth/browser/{session_id}/vnc")
    async def stream_browser_login_vnc(websocket: WebSocket, session_id: str) -> None:
        await vnc_manager.relay(websocket, session_id)

    @app.post("/api/auth/logout")
    async def logout(
        x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    ) -> dict[str, bool]:
        if x_session_token:
            ctx = manager.peek_session(x_session_token)
            call_upstream_logout = not (
                ctx is not None and hosting_service.has_account(ctx.user.username)
            )
            await manager.destroy_session(
                x_session_token, call_upstream_logout=call_upstream_logout
            )
        return {"ok": True}

    @app.get("/api/hosting", response_model=HostingStatusResponse)
    async def get_hosting(
        ctx: SessionContext = Depends(require_session),
    ) -> HostingStatusResponse:
        return HostingStatusResponse(hosting=hosting_service.get_hosting(ctx))

    @app.put("/api/hosting", response_model=HostingStatusResponse)
    async def update_hosting(
        payload: HostingUpdateRequest,
        ctx: SessionContext = Depends(require_session),
    ) -> HostingStatusResponse:
        hosting = await hosting_service.update_hosting(ctx, payload)
        return HostingStatusResponse(hosting=hosting)

    @app.post("/api/hosting/run-now", response_model=HostingStatusResponse)
    async def run_hosting_now(
        ctx: SessionContext = Depends(require_session),
    ) -> HostingStatusResponse:
        hosting = await hosting_service.run_now(ctx)
        return HostingStatusResponse(hosting=hosting)

    @app.delete("/api/hosting")
    async def delete_hosting(
        ctx: SessionContext = Depends(require_session),
    ) -> dict[str, bool]:
        await hosting_service.delete_hosting(ctx)
        return {"ok": True}

    @app.get("/api/session/status", response_model=SessionStatusResponse)
    async def session_status(
        ctx: SessionContext = Depends(require_session),
    ) -> SessionStatusResponse:
        return SessionStatusResponse(
            authenticated=True,
            expires_in=ctx.remaining_seconds(),
            user=ctx.user,
            programmes=ctx.programmes,
            active_programme_id=ctx.active_programme_id,
            levels=ctx.levels,
            active_level_id=ctx.active_level_id,
            active_task_id=ctx.active_task_id,
        )

    @app.get("/api/courses/lessons", response_model=LessonsResponse)
    async def get_lessons(
        level_id: str | None = Query(default=None),
        programme_id: str | None = Query(default=None),
        ctx: SessionContext = Depends(require_session),
    ) -> LessonsResponse:
        async with ctx.lock:
            if programme_id and programme_id != ctx.active_programme_id:
                prog = next((p for p in ctx.programmes if p.id == programme_id), None)
                if prog is None:
                    raise WisemanError(
                        ErrorCode.NOT_FOUND,
                        "Requested programme was not found in this session",
                        http_status=404,
                    )
                await ctx.client.launch_programme(prog, ctx.user.id)
                ctx.active_programme_id = prog.id
                levels, active_level_id = await ctx.client.fetch_levels()
                ctx.levels = levels
                ctx.active_level_id = active_level_id

            if level_id and level_id != ctx.active_level_id:
                await ctx.client.select_level(level_id)
                ctx.active_level_id = level_id
                for lvl in ctx.levels:
                    lvl.active = lvl.id == level_id

            lessons = await ctx.client.fetch_lessons(level_id=ctx.active_level_id)

        return LessonsResponse(
            levels=ctx.levels,
            active_level_id=ctx.active_level_id,
            lessons=lessons,
        )

    @app.post("/api/tasks", response_model=TaskSummaryResponse)
    async def create_task(
        payload: TaskCreateRequest,
        ctx: SessionContext = Depends(require_session),
    ) -> TaskSummaryResponse:
        if ctx.active_task_id is not None:
            existing = ctx.tasks.get(ctx.active_task_id)
            if existing and existing.status in ("queued", "running"):
                raise WisemanError(
                    ErrorCode.TASK_CONFLICT,
                    "A scoring task is already running for this session",
                    http_status=409,
                )

        task = ScoringTask(ctx, payload.lessons, payload.config)
        ctx.tasks[task.task_id] = task
        ctx.active_task_id = task.task_id
        task.start()
        return task.summary()

    @app.get("/api/tasks/{task_id}", response_model=TaskSummaryResponse)
    async def get_task(
        task_id: str,
        ctx: SessionContext = Depends(require_session),
    ) -> TaskSummaryResponse:
        task = ctx.tasks.get(task_id)
        if task is None:
            raise WisemanError(
                ErrorCode.NOT_FOUND,
                "Task not found",
                http_status=404,
            )
        return task.summary()

    @app.post("/api/tasks/{task_id}/cancel", response_model=TaskSummaryResponse)
    async def cancel_task(
        task_id: str,
        ctx: SessionContext = Depends(require_session),
    ) -> TaskSummaryResponse:
        task = ctx.tasks.get(task_id)
        if task is None:
            raise WisemanError(
                ErrorCode.NOT_FOUND,
                "Task not found",
                http_status=404,
            )
        task.request_cancel()
        return task.summary()

    @app.get("/api/tasks/{task_id}/events")
    async def stream_task_events(
        task_id: str,
        ctx: SessionContext = Depends(require_session),
    ) -> StreamingResponse:
        task = ctx.tasks.get(task_id)
        if task is None:
            raise WisemanError(
                ErrorCode.NOT_FOUND,
                "Task not found",
                http_status=404,
            )
        return StreamingResponse(
            task.subscribe(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    if resolved_static.is_dir():
        assets_dir = resolved_static / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        index_file = resolved_static / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                return JSONResponse(
                    status_code=404,
                    content={"error": {"code": "NOT_FOUND", "message": "API route not found"}},
                )
            candidate = (resolved_static / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and resolved_static.resolve() in candidate.parents
            ):
                return FileResponse(candidate)
            if index_file.is_file():
                return FileResponse(index_file)
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return app


app = create_app()
