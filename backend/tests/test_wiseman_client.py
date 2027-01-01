"""Tests for WisemanClient level activation before lesson list fetching."""

import json

import httpx
import pytest

from app.errors import ErrorCode, WisemanError
from app.models import ProgrammeInfo
from app.wiseman_client import DEFAULT_LMS_BASE, PORTAL_BASE, WisemanClient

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


@pytest.mark.asyncio
async def test_export_and_restore_portal_session_refreshes_and_notifies_listener() -> None:
    programme = ProgrammeInfo(
        id="p1",
        name="EB Reading",
        short_name="EB",
        slug="eb",
        launch_url="https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
        source="portal",
    )
    source = WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )
    source._access_token = "at-1"
    source._refresh_token = "rt-1"
    source.lms_base_url = "https://lms2.wiseman.com.hk"
    state = source.export_session_state(user_id="u1", programme=programme)
    await source.aclose()

    assert state == {
        "version": 1,
        "is_legacy": False,
        "refresh_token": "rt-1",
        "portal_base": "https://portal.wiseman.com.hk",
        "lms_base_url": "https://lms2.wiseman.com.hk",
        "user_id": "u1",
        "programme": programme.model_dump(),
    }

    refresh_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/user/auth/refresh"
        refresh_payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"accessToken": "at-2", "refreshToken": "rt-2"})

    async_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=httpx.Cookies(),
        follow_redirects=True,
    )
    restored = WisemanClient(http_client=async_http)
    listener_calls = 0

    def listener() -> None:
        nonlocal listener_calls
        listener_calls += 1

    restored.set_token_listener(listener)
    restored._level_activated = True
    restored.restore_session_state(state)
    try:
        assert restored._refresh_token == "rt-1"
        assert restored._access_token is None
        assert restored._level_activated is False
        assert restored.portal_base == state["portal_base"]
        assert restored.lms_base_url == state["lms_base_url"]
        assert restored.is_legacy is False
        await restored.refresh_access_token()
    finally:
        await restored.aclose()

    assert refresh_payloads == [{"refreshToken": "rt-1"}]
    assert restored._refresh_token == "rt-2"
    assert restored._access_token == "at-2"
    assert listener_calls == 1


@pytest.mark.asyncio
async def test_export_portal_session_without_refresh_token_raises_session_expired() -> None:
    client = WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )
    client.is_legacy = False
    client._refresh_token = None
    try:
        with pytest.raises(WisemanError) as exc_info:
            client.export_session_state(user_id="u1", programme=None)
    finally:
        await client.aclose()

    assert exc_info.value.code == ErrorCode.SESSION_EXPIRED
    assert exc_info.value.http_status == 401


@pytest.mark.asyncio
async def test_export_and_restore_legacy_cookies() -> None:
    source = WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )
    source.is_legacy = True
    source.lms_base_url = "https://2021-lms1.wiseman.com.hk"
    source._http.cookies.set(
        "JSESSIONID", "abc", domain="2021-lms1.wiseman.com.hk", path="/lms"
    )
    state = source.export_session_state(user_id="", programme=None)
    await source.aclose()

    assert state["version"] == 1
    assert state["is_legacy"] is True
    assert state["user_id"] == ""
    assert state["programme"] is None
    assert state["lms_base_url"] == "https://2021-lms1.wiseman.com.hk"
    assert {
        "name": "JSESSIONID",
        "value": "abc",
        "domain": "2021-lms1.wiseman.com.hk",
        "path": "/lms",
        "secure": False,
    } in state["cookies"]

    restored = WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )
    restored.restore_session_state(state)
    try:
        assert restored.is_legacy is True
        assert restored.lms_base_url == "https://2021-lms1.wiseman.com.hk"
        assert restored._http.cookies.get("JSESSIONID") == "abc"
    finally:
        await restored.aclose()


def test_restore_session_state_rejects_invalid_state() -> None:
    client = WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )
    with pytest.raises(ValueError):
        client.restore_session_state({})
    with pytest.raises(ValueError):
        client.restore_session_state({"version": 2, "is_legacy": False})


def _portal_session_state(**overrides) -> dict:
    state = {
        "version": 1,
        "is_legacy": False,
        "refresh_token": "rt-1",
        "portal_base": "https://portal.wiseman.com.hk",
        "lms_base_url": "https://lms1.wiseman.com.hk",
        "user_id": "u1",
        "programme": None,
    }
    state.update(overrides)
    return state


def _legacy_session_state(cookies=None, **overrides) -> dict:
    if cookies is None:
        cookies = [
            {
                "name": "JSESSIONID",
                "value": "cookie-1",
                "domain": "2021-lms1.wiseman.com.hk",
                "path": "/lms",
                "secure": False,
            }
        ]
    state = {
        "version": 1,
        "is_legacy": True,
        "cookies": cookies,
        "portal_base": "https://portal.wiseman.com.hk",
        "lms_base_url": "https://2021-lms1.wiseman.com.hk",
        "user_id": "",
        "programme": None,
    }
    state.update(overrides)
    return state


def _new_client() -> WisemanClient:
    return WisemanClient(
        http_client=httpx.AsyncClient(cookies=httpx.Cookies(), follow_redirects=True)
    )


@pytest.mark.parametrize(
    ("field", "bad_url"),
    [
        ("portal_base", "http://portal.wiseman.com.hk"),
        ("lms_base_url", "http://lms1.wiseman.com.hk"),
        ("portal_base", "ftp://portal.wiseman.com.hk"),
        ("portal_base", "https://evil.com"),
        ("lms_base_url", "https://wiseman.com.hk.evil.com"),
        ("lms_base_url", "https://evilwiseman.com.hk"),
        ("portal_base", "https://user:pass@portal.wiseman.com.hk"),
        ("lms_base_url", "https://user@lms1.wiseman.com.hk"),
        ("lms_base_url", "https://lms1.wiseman.com.hk/extra"),
        ("portal_base", "https://portal.wiseman.com.hk?x=1"),
        ("portal_base", "https://portal.wiseman.com.hk#frag"),
        ("portal_base", "https://.wiseman.com.hk"),
        ("portal_base", ""),
        ("lms_base_url", None),
    ],
)
def test_restore_session_state_rejects_invalid_base_urls(
    field: str, bad_url: object
) -> None:
    client = _new_client()
    state = _portal_session_state()
    state[field] = bad_url
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client.portal_base == PORTAL_BASE
    assert client.lms_base_url == DEFAULT_LMS_BASE
    assert client._refresh_token is None


@pytest.mark.parametrize(
    ("portal_base", "lms_base_url"),
    [
        ("https://portal.wiseman.com.hk", "https://lms1.wiseman.com.hk"),
        ("https://wiseman.com.hk", "https://2021-lms1.wiseman.com.hk"),
        ("https://PORTAL.WISEMAN.COM.HK", "https://lms2.wiseman.com.hk"),
    ],
)
def test_restore_session_state_accepts_valid_wiseman_https_bases(
    portal_base: str, lms_base_url: str
) -> None:
    client = _new_client()
    client.restore_session_state(
        _portal_session_state(portal_base=portal_base, lms_base_url=lms_base_url)
    )
    assert client.portal_base == portal_base
    assert client.lms_base_url == lms_base_url
    assert client._refresh_token == "rt-1"
    assert client.is_legacy is False


def test_restore_legacy_cookie_preserves_secure_flag() -> None:
    client = _new_client()
    client.restore_session_state(
        _legacy_session_state(
            cookies=[
                {
                    "name": "JSESSIONID",
                    "value": "abc",
                    "domain": "2021-lms1.wiseman.com.hk",
                    "path": "/lms",
                    "secure": True,
                }
            ]
        )
    )
    restored = [c for c in client._http.cookies.jar if c.name == "JSESSIONID"]
    assert len(restored) == 1
    assert restored[0].value == "abc"
    assert restored[0].secure is True
    assert restored[0].domain == "2021-lms1.wiseman.com.hk"
    assert restored[0].path == "/lms"


@pytest.mark.parametrize(
    "bad_domain",
    [
        "",
        None,
        "evil.com",
        "portal.wiseman.com.hk",
        "wiseman.com.hk.evil.com",
        "evilwiseman.com.hk",
        ".",
        "lms1.wiseman.com.hk evil.com",
        "lms1.wiseman.com.hk;evil",
    ],
)
def test_restore_legacy_rejects_invalid_cookie_domains(bad_domain: object) -> None:
    client = _new_client()
    client._http.cookies.set(
        "STALE", "old", domain="2021-lms1.wiseman.com.hk", path="/"
    )
    state = _legacy_session_state(
        cookies=[
            {
                "name": "JSESSIONID",
                "value": "abc",
                "domain": bad_domain,
                "path": "/lms",
                "secure": False,
            }
        ]
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client._http.cookies.get("STALE") == "old"


@pytest.mark.parametrize(
    ("name", "value", "path"),
    [
        ("", "abc", "/"),
        ("bad name", "abc", "/"),
        ("bad;name", "abc", "/"),
        ("bad,name", "abc", "/"),
        ("bad\nname", "abc", "/"),
        ("abc\n", "abc", "/"),
        ("JSESSIONID", "bad\r\nvalue", "/"),
        ("JSESSIONID", "bad;value", "/"),
        ("JSESSIONID", "bad value", "/"),
        ("JSESSIONID", "bad,value", "/"),
        ("JSESSIONID", "abc", "relative"),
        ("JSESSIONID", "abc", "/bad;path"),
        (None, "abc", "/"),
        ("JSESSIONID", None, "/"),
        ("JSESSIONID", 123, "/"),
    ],
)
def test_restore_legacy_rejects_invalid_cookie_fields(
    name: object, value: object, path: str
) -> None:
    client = _new_client()
    state = _legacy_session_state(
        cookies=[
            {
                "name": name,
                "value": value,
                "domain": "2021-lms1.wiseman.com.hk",
                "path": path,
                "secure": False,
            }
        ]
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert list(client._http.cookies.jar) == []


def test_restore_legacy_cookies_clears_stale_cookies() -> None:
    client = _new_client()
    client._http.cookies.set(
        "STALE", "old", domain="2021-lms1.wiseman.com.hk", path="/"
    )
    client.restore_session_state(_legacy_session_state())
    assert client._http.cookies.get("STALE") is None
    assert client._http.cookies.get("JSESSIONID") == "cookie-1"


def test_restore_legacy_rejects_non_dict_cookie_entries_and_missing_list() -> None:
    client = _new_client()
    with pytest.raises(ValueError):
        client.restore_session_state(_legacy_session_state(cookies=["not-a-dict"]))
    state = _legacy_session_state()
    del state["cookies"]
    with pytest.raises(ValueError):
        client.restore_session_state(state)


@pytest.mark.parametrize(
    ("field", "bad_url"),
    [
        ("portal_base", "https://portal.wiseman.com.hk:8443"),
        ("lms_base_url", "https://lms1.wiseman.com.hk:8080"),
        ("portal_base", "https://portal.wiseman.com.hk:abc"),
    ],
)
def test_restore_session_state_rejects_non_default_base_url_ports(
    field: str, bad_url: str
) -> None:
    client = _new_client()
    state = _portal_session_state()
    state[field] = bad_url
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client.portal_base == PORTAL_BASE
    assert client.lms_base_url == DEFAULT_LMS_BASE


def test_restore_base_urls_normalizes_trailing_slash_and_accepts_default_port() -> None:
    client = _new_client()
    client.restore_session_state(
        _portal_session_state(
            portal_base="https://portal.wiseman.com.hk/",
            lms_base_url="https://lms1.wiseman.com.hk:443/",
        )
    )
    assert client.portal_base == "https://portal.wiseman.com.hk"
    assert client.lms_base_url == "https://lms1.wiseman.com.hk:443"
    assert client.portal_api == "https://portal.wiseman.com.hk/api"


def test_restore_portal_session_clears_stale_cookies() -> None:
    client = _new_client()
    client._http.cookies.set("STALE", "old", domain="lms1.wiseman.com.hk", path="/")
    client.restore_session_state(_portal_session_state())
    assert client._http.cookies.get("STALE") is None
    assert client._refresh_token == "rt-1"


@pytest.mark.parametrize(
    "bad_launch_url",
    [
        "http://lms1.wiseman.com.hk/lms/user/otpLogin.do",
        "ftp://lms1.wiseman.com.hk/lms/user/otpLogin.do",
        "https://evil.com/lms/user/otpLogin.do",
        "https://wiseman.com.hk.evil.com/lms/user/otpLogin.do",
        "https://evilwiseman.com.hk/lms/user/otpLogin.do",
        "https://user:pass@lms1.wiseman.com.hk/lms/user/otpLogin.do",
        "https://user@lms1.wiseman.com.hk/lms/user/otpLogin.do",
        "https://lms1.wiseman.com.hk:8443/lms/user/otpLogin.do",
        "",
        "not-a-url",
        123,
    ],
)
def test_restore_portal_rejects_invalid_programme_launch_url(
    bad_launch_url: object,
) -> None:
    client = _new_client()
    state = _portal_session_state(
        programme={"id": "p1", "source": "portal", "launch_url": bad_launch_url}
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client._refresh_token is None


def test_restore_legacy_rejects_invalid_programme_launch_url() -> None:
    client = _new_client()
    state = _legacy_session_state(
        programme={
            "id": "legacy-eb",
            "source": "legacy",
            "launch_url": "https://evil.com/lms/user/secure/course/eb/select_level/",
        }
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client.is_legacy is False
    assert client._http.cookies.get("JSESSIONID") is None


def test_restore_portal_rejects_legacy_programme_source() -> None:
    client = _new_client()
    state = _portal_session_state(
        programme={
            "id": "legacy-eb",
            "source": "legacy",
            "launch_url": (
                "https://lms1.wiseman.com.hk/lms/user/secure/course/eb/select_level/"
            ),
        }
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client._refresh_token is None


@pytest.mark.parametrize("bad_programme", ["legacy", 123, ["p1"]])
def test_restore_rejects_non_dict_programme(bad_programme: object) -> None:
    client = _new_client()
    with pytest.raises(ValueError):
        client.restore_session_state(
            _portal_session_state(programme=bad_programme)
        )
    assert client._refresh_token is None


def test_restore_accepts_valid_programme_launch_url_preserved() -> None:
    programme = {
        "id": "p1",
        "name": "EB",
        "short_name": "EB",
        "slug": "eb",
        "launch_url": "https://lms1.wiseman.com.hk/lms/user/otpLogin.do?source=portal",
        "source": "portal",
        "school_name": "",
    }
    state = _portal_session_state(programme=programme)
    client = _new_client()
    client.restore_session_state(state)
    assert state["programme"]["launch_url"] == programme["launch_url"]
    assert client._refresh_token == "rt-1"

    client.restore_session_state(_portal_session_state(programme={"launch_url": None}))
    assert client._refresh_token == "rt-1"

    legacy_programme = {
        "id": "legacy-eb",
        "source": "legacy",
        "launch_url": (
            "https://2021-lms1.wiseman.com.hk/lms/user/secure/course/eb/select_level/"
        ),
    }
    client.restore_session_state(_legacy_session_state(programme=legacy_programme))
    assert client.is_legacy is True
    assert client._http.cookies.get("JSESSIONID") == "cookie-1"


@pytest.mark.parametrize(
    ("field", "bad_url"),
    [
        ("portal_base", "https://portal.wiseman.com.hk/?"),
        ("portal_base", "https://portal.wiseman.com.hk/#"),
        ("lms_base_url", "https://lms1.wiseman.com.hk?"),
        ("lms_base_url", "https://lms1.wiseman.com.hk#"),
        ("portal_base", "https://portal.wiseman.com.hk/?x=1"),
    ],
)
def test_restore_base_urls_reject_raw_query_or_fragment(
    field: str, bad_url: str
) -> None:
    client = _new_client()
    state = _portal_session_state()
    state[field] = bad_url
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client.portal_base == PORTAL_BASE
    assert client.lms_base_url == DEFAULT_LMS_BASE


@pytest.mark.parametrize(
    "bad_launch_url",
    [
        "https://lms1.wiseman.com.hk/lms/user/otpLogin.do#",
        "https://lms1.wiseman.com.hk/lms/user/otpLogin.do#frag",
        "https://lms1.wiseman.com.hk/lms/user/otpLogin.do?a=1#",
    ],
)
def test_restore_rejects_programme_launch_url_with_fragment(
    bad_launch_url: str,
) -> None:
    client = _new_client()
    state = _portal_session_state(
        programme={"id": "p1", "source": "portal", "launch_url": bad_launch_url}
    )
    with pytest.raises(ValueError):
        client.restore_session_state(state)
    assert client._refresh_token is None
