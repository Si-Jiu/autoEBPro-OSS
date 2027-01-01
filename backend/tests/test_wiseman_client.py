"""Tests for WisemanClient level activation before lesson list fetching."""

import json

import httpx
import pytest

from app.errors import ErrorCode, WisemanError
from app.wiseman_client import WisemanClient

LEVELS_HTML = """
<a class="level-option" data-active="true" href="/lms/user/secure/course/eb/select_level/selectDashboard.do?id=lvl3">
  <h4>EB Level 3</h4>
</a>
<a class="level-option" data-active="false" href="/lms/user/secure/course/eb/select_level/selectDashboard.do?id=lvl4">
  <h4>EB Level 4</h4>
</a>
"""

LESSONS_HTML = """
<table><tbody>
  <tr>
    <td><i class="wmi">teachers_pick</i></td>
    <td>14 Sep</td>
    <td>
      <div><span>Theme</span> / <span>Module</span></div>
      <div><a class="popup" data-id="les1" data-from="lesson">Lesson 1</a></div>
    </td>
    <td><i class="wmi" title="New">new</i></td>
    <td>-</td>
    <td>30 Jun</td>
  </tr>
</tbody></table>
"""


@pytest.mark.asyncio
async def test_login_activates_default_level_before_fetching_lessons() -> None:
    seen_urls: list[str] = []
    level_activated = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal level_activated
        url = str(request.url)
        seen_urls.append(f"{request.method} {request.url.path}?{request.url.query.decode()}")

        if url.endswith("/api/user/auth/login"):
            payload = json.loads(request.content)
            assert payload["username"] == "stu"
            assert payload["password"] == "pw"
            assert payload["turnstileToken"] == "ts-token"
            return httpx.Response(
                200,
                json={
                    "accessToken": "at-1",
                    "refreshToken": "rt-1",
                    "user": {"id": "u1", "username": "stu", "name": "Student"},
                    "sessionTimeout": 10800,
                },
            )
        if url.endswith("/api/user/auth/me"):
            assert request.headers.get("authorization") == "Bearer at-1"
            return httpx.Response(
                200, json={"id": "u1", "username": "stu", "name": "Student", "role": "student"}
            )
        if url.endswith("/api/user/programmes"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "p1",
                        "name": "EB Reading",
                        "shortName": "EB",
                        "slug": "eb",
                        "launchUrl": "https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
                        "source": "portal",
                    }
                ],
            )
        if url.endswith("/api/user/auth/otp/launch"):
            return httpx.Response(200, json={"otp": "otp123"})
        if "/lms/user/otpLogin.do" in url:
            return httpx.Response(200, text="<html>Select Level</html>")
        if url.endswith("/lms/user/secure/course/eb/select_level/"):
            return httpx.Response(200, text=LEVELS_HTML)
        if "/lms/user/secure/course/eb/select_level/selectDashboard.do" in url:
            assert request.url.params.get("id") == "lvl3"
            level_activated = True
            return httpx.Response(200, text="<html>Dashboard</html>")
        if "/lms/user/secure/course/eb/select_lesson/goLessonListWithLevelId.do" in url:
            # Must only return lessons after selectDashboard.do initialized the level in session
            return httpx.Response(200, text=LESSONS_HTML if level_activated else "<html></html>")
        raise AssertionError(f"Unexpected request: {url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        res = await client.login("stu", "pw", "ts-token")
    finally:
        await client.aclose()

    assert res.active_level_id == "lvl3"
    assert len(res.lessons) == 1
    assert res.lessons[0].lesson_id == "les1"
    select_idx = next(i for i, u in enumerate(seen_urls) if "selectDashboard.do" in u)
    list_idx = next(i for i, u in enumerate(seen_urls) if "goLessonListWithLevelId.do" in u)
    assert select_idx < list_idx


@pytest.mark.asyncio
async def test_login_without_turnstile_token_requires_vnc_flow() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected request: {request.url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        with pytest.raises(WisemanError) as exc_info:
            await client.login("stu", "pw")
    finally:
        await client.aclose()

    assert exc_info.value.code == ErrorCode.VALIDATION_ERROR
    assert exc_info.value.http_status == 400


@pytest.mark.asyncio
async def test_login_with_tokens_seeds_portal_cookies_for_portal_api() -> None:
    seen_cookies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/user/auth/me"):
            seen_cookies.append(request.headers.get("cookie") or "")
            return httpx.Response(
                200,
                json={"id": "u1", "username": "stu", "name": "Student", "role": "student"},
            )
        if url.endswith("/api/user/programmes"):
            assert "portal_sess=abc" in (request.headers.get("cookie") or "")
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "p1",
                        "name": "EB Reading",
                        "shortName": "EB",
                        "slug": "eb",
                        "launchUrl": "https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
                        "source": "portal",
                    }
                ],
            )
        if url.endswith("/api/user/auth/otp/launch"):
            return httpx.Response(200, json={"otp": "otp123"})
        if "/lms/user/otpLogin.do" in url:
            return httpx.Response(200, text="<html>Select Level</html>")
        if url.endswith("/lms/user/secure/course/eb/select_level/"):
            return httpx.Response(200, text=LEVELS_HTML)
        if "/lms/user/secure/course/eb/select_level/selectDashboard.do" in url:
            return httpx.Response(200, text="<html>Dashboard</html>")
        if "/lms/user/secure/course/eb/select_lesson/goLessonListWithLevelId.do" in url:
            return httpx.Response(200, text=LESSONS_HTML)
        raise AssertionError(f"Unexpected request: {url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        res = await client.login_with_tokens(
            "stu",
            {"accessToken": "at-1", "refreshToken": "rt-1"},
            cookies=[
                {
                    "name": "portal_sess",
                    "value": "abc",
                    "domain": "portal.wiseman.com.hk",
                    "path": "/",
                }
            ],
        )
    finally:
        await client.aclose()

    assert res.user.id == "u1"
    assert any("portal_sess=abc" in header for header in seen_cookies)


@pytest.mark.asyncio
async def test_login_with_tokens_reports_upstream_path_on_401() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/user/auth/me"):
            return httpx.Response(401, json={"message": "Unauthorized"})
        if url.endswith("/api/user/auth/refresh"):
            return httpx.Response(401, json={"message": "Invalid refresh token"})
        raise AssertionError(f"Unexpected request: {url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        with pytest.raises(WisemanError) as exc_info:
            await client.login_with_tokens(
                "stu", {"accessToken": "at-1", "refreshToken": "rt-1"}
            )
    finally:
        await client.aclose()

    assert exc_info.value.code == ErrorCode.SESSION_EXPIRED
    assert exc_info.value.http_status == 401
    assert exc_info.value.upstream_path == "/api/user/auth/refresh"


@pytest.mark.asyncio
async def test_login_maps_turnstile_failure_error_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/api/user/auth/login"):
            return httpx.Response(
                400,
                json={
                    "message": "Could not verify you are human. Please try again.",
                    "errorCode": "AUTH_TURNSTILE_FAILED",
                },
            )
        raise AssertionError(f"Unexpected request: {url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        with pytest.raises(WisemanError) as exc_info:
            await client.login("stu", "pw", "bad-token")
    finally:
        await client.aclose()

    assert exc_info.value.code == ErrorCode.TURNSTILE_FAILED
    assert exc_info.value.http_status == 400


@pytest.mark.asyncio
async def test_login_refreshes_expired_access_token_on_401() -> None:
    me_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal me_calls
        url = str(request.url)
        if url.endswith("/api/user/auth/login"):
            return httpx.Response(
                200,
                json={
                    "accessToken": "at-1",
                    "refreshToken": "rt-1",
                    "user": {"id": "u1"},
                    "sessionTimeout": 10800,
                },
            )
        if url.endswith("/api/user/auth/refresh"):
            payload = json.loads(request.content)
            assert payload == {"refreshToken": "rt-1"}
            return httpx.Response(200, json={"accessToken": "at-2", "refreshToken": "rt-2"})
        if url.endswith("/api/user/auth/me"):
            me_calls += 1
            if me_calls == 1:
                assert request.headers.get("authorization") == "Bearer at-1"
                return httpx.Response(401, json={"message": "Unauthorized"})
            assert request.headers.get("authorization") == "Bearer at-2"
            return httpx.Response(
                200, json={"id": "u1", "username": "stu", "name": "Student", "role": "student"}
            )
        if url.endswith("/api/user/programmes"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "p1",
                        "name": "EB Reading",
                        "shortName": "EB",
                        "slug": "eb",
                        "launchUrl": "https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
                        "source": "portal",
                    }
                ],
            )
        if url.endswith("/api/user/auth/otp/launch"):
            assert request.headers.get("authorization") == "Bearer at-2"
            return httpx.Response(200, json={"otp": "otp123"})
        if "/lms/user/otpLogin.do" in url:
            return httpx.Response(200, text="<html>Select Level</html>")
        if url.endswith("/lms/user/secure/course/eb/select_level/"):
            return httpx.Response(200, text=LEVELS_HTML)
        if "/lms/user/secure/course/eb/select_level/selectDashboard.do" in url:
            return httpx.Response(200, text="<html>Dashboard</html>")
        if "/lms/user/secure/course/eb/select_lesson/goLessonListWithLevelId.do" in url:
            return httpx.Response(200, text=LESSONS_HTML)
        raise AssertionError(f"Unexpected request: {url}")

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    client = WisemanClient(http_client=async_http)
    try:
        res = await client.login("stu", "pw", "ts-token")
    finally:
        await client.aclose()

    assert me_calls == 2
    assert res.user.id == "u1"
    assert client._access_token == "at-2"
    assert client._refresh_token == "rt-2"
