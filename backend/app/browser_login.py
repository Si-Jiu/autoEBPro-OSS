"""Playwright-assisted Portal login.

The Portal login endpoint requires a Cloudflare Turnstile token whose siteKey is
domain-locked to portal.wiseman.com.hk, so the web frontend cannot render the
widget on arbitrary domains. This module opens the real Portal page in a visible
Chromium window (on the machine running the backend), pre-fills credentials,
waits for the user to complete the Turnstile challenge, and captures the
access/refresh tokens from the login response.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from .config import settings
from .errors import ErrorCode, WisemanError

PORTAL_URL = "https://portal.wiseman.com.hk/"
LOGIN_PATH_SUFFIX = "/api/user/auth/login"
_TURNSTILE_POLL_SEC = 0.4
_CHROMIUM_CANDIDATES = (
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/sbin/chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/snap/bin/chromium",
)

_login_lock = asyncio.Lock()


def _find_chromium() -> str | None:
    if settings.chromium_path:
        return settings.chromium_path
    for candidate in _CHROMIUM_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def handle_login_response(status: int, data: Any) -> dict[str, Any]:
    if status == 200 and isinstance(data, dict):
        if data.get("accessToken") and data.get("refreshToken"):
            return data
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            "Portal login response is missing accessToken/refreshToken",
            http_status=502,
            retryable=True,
        )

    err_code = data.get("errorCode") if isinstance(data, dict) else None
    message = data.get("message") if isinstance(data, dict) else None

    if err_code == "AUTH_TURNSTILE_FAILED":
        raise WisemanError(
            ErrorCode.TURNSTILE_FAILED,
            str(message or "Human verification failed; please try again"),
            http_status=400,
        )
    if status == 401 or err_code in (
        "AUTH_INVALID_CREDENTIALS",
        "INVALID_CREDENTIALS",
    ):
        raise WisemanError(
            ErrorCode.INVALID_CREDENTIALS,
            "Invalid username or password",
            http_status=401,
        )
    if status == 429:
        raise WisemanError(
            ErrorCode.RATE_LIMITED,
            "Too many requests to Wiseman; please retry later",
            http_status=429,
            retryable=True,
        )
    if status >= 500:
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            f"Wiseman server returned HTTP {status}",
            http_status=502,
            retryable=True,
        )
    detail = message or f"HTTP {status}"
    raise WisemanError(
        ErrorCode.VALIDATION_ERROR,
        f"Portal login failed: {detail}",
        http_status=400,
    )


async def _run_login_page(
    browser: Any,
    username: str,
    password: str,
    timeout: float,
) -> dict[str, Any]:
    context = await browser.new_context(viewport={"width": 1280, "height": 860})
    page = await context.new_page()
    loop = asyncio.get_running_loop()
    login_future: asyncio.Future[tuple[int, Any]] = loop.create_future()

    async def _on_response(resp: Any) -> None:
        try:
            path = resp.url.split("?", 1)[0]
            if resp.request.method != "POST" or not path.endswith(LOGIN_PATH_SUFFIX):
                return
            try:
                data: Any = await resp.json()
            except Exception:
                try:
                    data = {"message": await resp.text()}
                except Exception:
                    data = {}
            if not login_future.done():
                login_future.set_result((resp.status, data))
        except Exception as exc:  # pragma: no cover - defensive
            if not login_future.done():
                login_future.set_exception(exc)

    page.on("response", lambda resp: asyncio.create_task(_on_response(resp)))

    try:
        await page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=30000)
        try:
            await page.bring_to_front()
        except Exception:
            pass

        username_input = page.locator('input[name="username"]')
        password_input = page.locator('input[name="password"]')
        await username_input.wait_for(state="visible", timeout=15000)
        await password_input.wait_for(state="visible", timeout=15000)
        await username_input.fill(username)
        await password_input.fill(password)

        deadline = loop.time() + timeout
        submitted = False

        while not login_future.done():
            if page.is_closed():
                raise WisemanError(
                    ErrorCode.VALIDATION_ERROR,
                    "登录浏览器窗口已关闭，登录已取消",
                    http_status=400,
                )
            if loop.time() >= deadline:
                raise WisemanError(
                    ErrorCode.BROWSER_LOGIN_ERROR,
                    "等待浏览器完成人机验证超时，请重试",
                    http_status=504,
                    retryable=True,
                )

            if not submitted:
                try:
                    token_ready = await page.evaluate(
                        """() => Array.from(
                            document.querySelectorAll('input[name="cf-turnstile-response"]')
                        ).some((el) => typeof el.value === 'string' && el.value.length > 20)"""
                    )
                except Exception:
                    token_ready = False

                if token_ready:
                    try:
                        submit_btn = page.locator('form button[type="submit"]').first
                        if await submit_btn.count() == 0:
                            submit_btn = page.get_by_role(
                                "button", name="Sign in"
                            ).first
                        await submit_btn.click(timeout=3000)
                        submitted = True
                    except Exception:
                        pass

            await asyncio.sleep(_TURNSTILE_POLL_SEC)

        status, data = login_future.result()
    finally:
        try:
            await context.close()
        except Exception:
            pass

    return handle_login_response(status, data)


async def browser_portal_login(
    username: str,
    password: str,
    *,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Open a visible browser on the Portal login page and capture login tokens."""

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "Playwright is not installed on the server; run pip install playwright",
            http_status=500,
        ) from exc

    wait_seconds = timeout if timeout is not None else settings.login_browser_timeout

    async with _login_lock:
        try:
            async with async_playwright() as pw:
                launch_kwargs: dict[str, Any] = {
                    "headless": settings.login_browser_headless,
                    "args": ["--no-sandbox", "--disable-dev-shm-usage"],
                }
                executable = _find_chromium()
                if executable:
                    launch_kwargs["executable_path"] = executable

                try:
                    browser = await pw.chromium.launch(**launch_kwargs)
                except Exception as exc:
                    raise WisemanError(
                        ErrorCode.BROWSER_LOGIN_ERROR,
                        (
                            "无法启动登录浏览器（请确认运行后端的机器有图形桌面 / DISPLAY，"
                            f"且 Chromium 可执行文件可用）：{exc}"
                        ),
                        http_status=502,
                    ) from exc

                try:
                    return await _run_login_page(
                        browser, username, password, wait_seconds
                    )
                finally:
                    await browser.close()
        except WisemanError:
            raise
        except Exception as exc:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"浏览器登录流程异常：{exc}",
                http_status=502,
            ) from exc
