"""Pure-HTTP async client for Wiseman Portal, LMS, and SCORM 1.2 endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from http.cookiejar import Cookie
import json
import re
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote, urlencode, urlparse, urlsplit

import httpx

from .config import settings
from .errors import ErrorCode, WisemanError
from .models import LessonItem, LevelInfo, ProgrammeInfo, UserInfo
from .parsers import (
    is_legacy_login_page,
    is_session_timeout_page,
    parse_lessons,
    parse_levels,
)
from .scorm import build_cmi_payload, extract_scorm_token

PORTAL_BASE = "https://portal.wiseman.com.hk"
PORTAL_API = f"{PORTAL_BASE}/api"
LEGACY_LOGIN_URL = "https://2021-lms1.wiseman.com.hk/lms/user/login.do"
DEFAULT_LMS_BASE = "https://lms1.wiseman.com.hk"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_WISEMAN_DOMAIN = "wiseman.com.hk"
_COOKIE_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")


def _has_unsafe_chars(value: str, extra: str = "") -> bool:
    return any(
        ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() or ch in extra
        for ch in value
    )


def _is_wiseman_host(host: str) -> bool:
    host = host.lower()
    if not host or host.startswith(".") or host.endswith(".") or ".." in host:
        return False
    return host == _WISEMAN_DOMAIN or host.endswith(f".{_WISEMAN_DOMAIN}")


def _validate_wiseman_url(
    value: Any, field_name: str, *, allow_path_and_query: bool
) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid {field_name}")
    if _has_unsafe_chars(value):
        raise ValueError(f"Invalid {field_name}")
    if not allow_path_and_query and ("?" in value or "#" in value):
        raise ValueError(f"{field_name} must not contain a query or fragment")
    if allow_path_and_query and "#" in value:
        raise ValueError(f"{field_name} must not contain a fragment")
    parsed = urlsplit(value)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"{field_name} must use https")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{field_name} must not contain user credentials")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name}") from exc
    if port not in (None, 443):
        raise ValueError(f"{field_name} must use the default https port")
    if parsed.fragment:
        raise ValueError(f"{field_name} must not contain a fragment")
    hostname = parsed.hostname
    if not hostname or not _is_wiseman_host(hostname):
        raise ValueError(f"{field_name} must be a Wiseman host")
    if not allow_path_and_query:
        if parsed.query or parsed.path not in ("", "/"):
            raise ValueError(
                f"{field_name} must not contain a path, query, or fragment"
            )
        return f"https://{parsed.netloc}"
    return value


def _validate_wiseman_base_url(value: Any, field_name: str) -> str:
    return _validate_wiseman_url(value, field_name, allow_path_and_query=False)


def _validate_programme_state(programme: Any, *, is_legacy: bool) -> None:
    if programme is None:
        return
    if not isinstance(programme, dict):
        raise ValueError("Invalid programme in session state")
    source = programme.get("source")
    if source is not None:
        if not isinstance(source, str):
            raise ValueError("Invalid programme source")
        if not is_legacy and source == "legacy":
            raise ValueError(
                "Legacy programme is not allowed in a portal session state"
            )
    launch_url = programme.get("launch_url")
    if launch_url is not None:
        _validate_wiseman_url(
            launch_url, "programme.launch_url", allow_path_and_query=True
        )


def _validate_cookie_domain(value: Any, lms_host: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Cookie domain is required")
    if _has_unsafe_chars(value, ";,@/\\"):
        raise ValueError("Invalid cookie domain")
    normalized = value.lower()
    host = normalized[1:] if normalized.startswith(".") else normalized
    if not _is_wiseman_host(host):
        raise ValueError("Cookie domain must be a Wiseman host")
    lms_host_lower = lms_host.lower()
    if lms_host_lower != host and not lms_host_lower.endswith(f".{host}"):
        raise ValueError("Cookie domain does not match LMS host")
    return normalized


def _build_legacy_cookie(entry: Any, lms_host: str) -> Cookie:
    if not isinstance(entry, dict):
        raise ValueError("Invalid cookie entry")
    name = entry.get("name")
    value = entry.get("value")
    if not isinstance(name, str) or not name or not _COOKIE_NAME_RE.fullmatch(name):
        raise ValueError("Invalid cookie name")
    if not isinstance(value, str) or _has_unsafe_chars(value, ";,"):
        raise ValueError("Invalid cookie value")
    domain = _validate_cookie_domain(entry.get("domain"), lms_host)
    path_value = entry.get("path")
    if path_value is None or path_value == "":
        path = "/"
    elif (
        isinstance(path_value, str)
        and path_value.startswith("/")
        and not _has_unsafe_chars(path_value, ";,")
    ):
        path = path_value
    else:
        raise ValueError("Invalid cookie path")
    secure_value = entry.get("secure", False)
    if not isinstance(secure_value, bool):
        raise ValueError("Invalid cookie secure flag")
    return Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=bool(domain),
        domain_initial_dot=domain.startswith("."),
        path=path,
        path_specified=bool(path),
        secure=secure_value,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest={},
        rfc2109=False,
    )


@dataclass
class LoginResult:
    user: UserInfo
    programmes: list[ProgrammeInfo]
    active_programme_id: str | None
    levels: list[LevelInfo]
    active_level_id: str | None
    lessons: list[LessonItem]


@dataclass
class SubmitResult:
    score: int
    lesson_status: str
    http_status: int


class WisemanClient:
    """Isolated per-session HTTP client maintaining its own CookieJar."""

    def __init__(
        self,
        timeout: float = settings.upstream_timeout,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._http = http_client or httpx.AsyncClient(
            cookies=httpx.Cookies(),
            follow_redirects=True,
            timeout=httpx.Timeout(timeout),
            headers=DEFAULT_HEADERS,
        )
        self.portal_base: str = PORTAL_BASE
        self.lms_base_url: str = DEFAULT_LMS_BASE
        self.is_legacy: bool = False
        self.active_level_id: str | None = None
        self._level_activated: bool = False
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._session_timeout: int | None = None
        self._token_listener: Callable[[], None] | None = None

    @property
    def portal_api(self) -> str:
        return f"{self.portal_base}/api"

    async def aclose(self) -> None:
        await self._http.aclose()

    def set_token_listener(self, listener: Callable[[], None] | None) -> None:
        self._token_listener = listener

    def export_session_state(
        self, *, user_id: str, programme: ProgrammeInfo | None
    ) -> dict[str, Any]:
        state: dict[str, Any] = {
            "version": 1,
            "is_legacy": self.is_legacy,
            "portal_base": self.portal_base,
            "lms_base_url": self.lms_base_url,
            "user_id": user_id,
            "programme": programme.model_dump() if programme is not None else None,
        }
        if self.is_legacy:
            state["cookies"] = [
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path,
                    "secure": bool(cookie.secure),
                }
                for cookie in self._http.cookies.jar
            ]
            return state
        if not self._refresh_token:
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Wiseman session expired; please log in again",
                http_status=401,
                retryable=False,
            )
        state["refresh_token"] = self._refresh_token
        return state

    def restore_session_state(self, state: dict[str, Any]) -> None:
        if not isinstance(state, dict) or state.get("version") != 1:
            raise ValueError("Unsupported or invalid session state")

        portal_base = _validate_wiseman_base_url(
            state.get("portal_base"), "portal_base"
        )
        lms_base_url = _validate_wiseman_base_url(
            state.get("lms_base_url"), "lms_base_url"
        )
        is_legacy = state.get("is_legacy", False)
        if not isinstance(is_legacy, bool):
            raise ValueError("Invalid is_legacy flag")
        _validate_programme_state(state.get("programme"), is_legacy=is_legacy)

        prepared_cookies: list[Cookie] = []
        refresh_token: str | None = None
        if is_legacy:
            raw_cookies = state.get("cookies")
            if not isinstance(raw_cookies, list):
                raise ValueError("Legacy session state missing cookies list")
            lms_host = urlsplit(lms_base_url).hostname or ""
            prepared_cookies = [
                _build_legacy_cookie(entry, lms_host) for entry in raw_cookies
            ]
        else:
            raw_refresh_token = state.get("refresh_token")
            if raw_refresh_token is not None and not isinstance(
                raw_refresh_token, str
            ):
                raise ValueError("Invalid refresh token")
            refresh_token = raw_refresh_token or None

        self.portal_base = portal_base
        self.lms_base_url = lms_base_url
        self.is_legacy = is_legacy
        self._access_token = None
        self._level_activated = False
        self.active_level_id = None
        self._http.cookies.jar.clear()

        if is_legacy:
            self._refresh_token = None
            for cookie in prepared_cookies:
                self._http.cookies.jar.set_cookie(cookie)
        else:
            self._refresh_token = refresh_token

    async def refresh_access_token(self) -> None:
        await self._refresh_access_token()

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Upstream request timed out: {exc}",
                http_status=504,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Upstream network error: {exc}",
                http_status=502,
                retryable=True,
            ) from exc

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        is_portal_url = url.startswith(self.portal_api)
        is_public_auth_url = url.endswith(
            ("/user/auth/login", "/user/auth/refresh", "/user/auth/turnstile", "/user/auth/otp/login")
        )
        if is_portal_url and not is_public_auth_url:
            headers = dict(kwargs.get("headers") or {})
            if self._access_token and "Authorization" not in headers:
                headers["Authorization"] = f"Bearer {self._access_token}"
            kwargs["headers"] = headers

        resp = await self._send(method, url, **kwargs)

        if (
            resp.status_code == 401
            and is_portal_url
            and not is_public_auth_url
            and self._refresh_token
        ):
            await self._refresh_access_token()
            headers = dict(kwargs.get("headers") or {})
            headers["Authorization"] = f"Bearer {self._access_token}"
            kwargs["headers"] = headers
            resp = await self._send(method, url, **kwargs)

        return resp

    async def _refresh_access_token(self) -> None:
        if not self._refresh_token:
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Wiseman session expired; please log in again",
                http_status=401,
                retryable=False,
            )
        refresh_resp = await self._send(
            "POST",
            f"{self.portal_api}/user/auth/refresh",
            json={"refreshToken": self._refresh_token},
            headers={
                "Origin": self.portal_base,
                "Referer": f"{self.portal_base}/",
                "Content-Type": "application/json",
            },
        )
        if refresh_resp.status_code == 401:
            self._access_token = None
            self._refresh_token = None
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Wiseman session expired; please log in again",
                http_status=401,
                retryable=False,
                upstream_path=self._response_path(refresh_resp),
            )
        if refresh_resp.status_code >= 400:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Portal token refresh failed with HTTP {refresh_resp.status_code}",
                http_status=502,
                retryable=True,
                upstream_path=self._response_path(refresh_resp),
            )
        try:
            data = refresh_resp.json()
        except ValueError as exc:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "Portal token refresh returned non-JSON response",
                http_status=502,
                retryable=True,
                upstream_path=self._response_path(refresh_resp),
            ) from exc
        self._store_tokens(data)

    def _store_tokens(self, data: Any) -> None:
        if not isinstance(data, dict):
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "Portal auth response missing tokens",
                http_status=502,
                retryable=True,
            )
        access_token = data.get("accessToken")
        refresh_token = data.get("refreshToken")
        if not access_token or not refresh_token:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "Portal auth response missing accessToken or refreshToken",
                http_status=502,
                retryable=True,
            )
        self._access_token = str(access_token)
        self._refresh_token = str(refresh_token)
        session_timeout = data.get("sessionTimeout")
        if isinstance(session_timeout, int) and session_timeout > 0:
            self._session_timeout = session_timeout
        if self._token_listener is not None:
            self._token_listener()

    @staticmethod
    def _response_path(resp: httpx.Response) -> str | None:
        """Return only the request path (never query string) for diagnostics."""

        request = getattr(resp, "request", None)
        url = str(request.url) if request is not None else str(resp.url)
        path = urlparse(url).path
        return path or None

    def _check_upstream_status(
        self, resp: httpx.Response, *, on_login: bool = False
    ) -> None:
        path = self._response_path(resp)
        if resp.status_code == 429:
            raise WisemanError(
                ErrorCode.RATE_LIMITED,
                "Too many requests to Wiseman; please retry later",
                http_status=429,
                retryable=True,
                upstream_path=path,
            )
        if resp.status_code == 401:
            if on_login:
                raise WisemanError(
                    ErrorCode.INVALID_CREDENTIALS,
                    "Invalid username or password",
                    http_status=401,
                    retryable=False,
                    upstream_path=path,
                )
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Wiseman session expired",
                http_status=401,
                retryable=False,
                upstream_path=path,
            )
        if resp.status_code >= 500:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Wiseman server returned HTTP {resp.status_code}",
                http_status=502,
                retryable=True,
                upstream_path=path,
            )

    def _ensure_lms_alive(self, resp: httpx.Response) -> None:
        url_str = str(resp.url)
        text = resp.text
        if is_session_timeout_page(url_str, text) or is_legacy_login_page(url_str, text):
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Wiseman LMS session expired; please log in again",
                http_status=401,
                retryable=False,
                upstream_path=self._response_path(resp),
            )

    async def get_turnstile_config(self) -> dict[str, Any]:
        resp = await self._request(
            "GET",
            f"{self.portal_api}/user/auth/turnstile",
            headers={"Origin": self.portal_base, "Referer": f"{self.portal_base}/"},
        )
        self._check_upstream_status(resp)
        if resp.status_code >= 400:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Portal turnstile config failed with HTTP {resp.status_code}",
                http_status=502,
                retryable=True,
            )
        try:
            data = resp.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    async def login(
        self,
        username: str,
        password: str,
        turnstile_token: str | None = None,
    ) -> LoginResult:
        clean_user = username.strip()
        if not clean_user or not password:
            raise WisemanError(
                ErrorCode.VALIDATION_ERROR,
                "Username and password are required",
                http_status=400,
            )

        if clean_user.lower().startswith("hkcnp"):
            return await self._login_legacy(clean_user, password)

        clean_turnstile = (turnstile_token or "").strip()
        self.is_legacy = False

        if not clean_turnstile:
            raise WisemanError(
                ErrorCode.VALIDATION_ERROR,
                "Turnstile token is required for direct login; use the VNC browser login flow",
                http_status=400,
            )

        login_payload = {
            "username": clean_user,
            "password": password,
            "turnstileToken": clean_turnstile,
        }
        portal_headers = {
            "Origin": PORTAL_BASE,
            "Referer": f"{PORTAL_BASE}/",
            "Content-Type": "application/json",
        }
        resp = await self._request(
            "POST",
            f"{self.portal_api}/user/auth/login",
            json=login_payload,
            headers=portal_headers,
        )
        self._check_upstream_status(resp, on_login=True)

        try:
            body = resp.json()
        except ValueError:
            body = {}

        if resp.status_code >= 400:
            err_code = body.get("errorCode") if isinstance(body, dict) else None
            upstream_code = err_code if isinstance(err_code, str) else None
            if err_code == "AUTH_TURNSTILE_FAILED":
                raise WisemanError(
                    ErrorCode.TURNSTILE_FAILED,
                    "Human verification failed; please try again",
                    http_status=400,
                    upstream_code=upstream_code,
                )
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"Portal login failed with HTTP {resp.status_code}",
                http_status=502,
                retryable=False,
                upstream_code=upstream_code,
            )

        if not isinstance(body, dict):
            body = {}
        return await self._finish_portal_login(body, clean_user)

    def _seed_portal_cookies(
        self, cookies: Iterable[Mapping[str, Any]] | None
    ) -> None:
        if not cookies:
            return
        for item in cookies:
            name = str(item.get("name") or "").strip()
            value = item.get("value")
            if not name or value is None:
                continue
            domain = str(item.get("domain") or "portal.wiseman.com.hk")
            path = str(item.get("path") or "/")
            self._http.cookies.set(name, str(value), domain=domain, path=path)

    async def login_with_tokens(
        self,
        username: str,
        tokens: dict[str, Any],
        *,
        cookies: Iterable[Mapping[str, Any]] | None = None,
    ) -> LoginResult:
        """Finish a Portal login using pre-captured auth tokens (e.g. from VNC login)."""

        self.is_legacy = False
        # Portal's browser client runs in cookie mode; forward the captured
        # auth cookies alongside the Bearer token so Portal API calls match
        # the authenticated browser session.
        self._seed_portal_cookies(cookies)
        return await self._finish_portal_login(tokens, username.strip())

    async def _finish_portal_login(
        self, body: dict[str, Any], clean_user: str
    ) -> LoginResult:
        self._store_tokens(body)
        login_user_raw = body.get("user")
        login_user: dict[str, Any] = (
            login_user_raw if isinstance(login_user_raw, dict) else {}
        )

        me_resp = await self._request(
            "GET",
            f"{self.portal_api}/user/auth/me",
            headers={"Origin": self.portal_base, "Referer": f"{self.portal_base}/home"},
        )
        self._check_upstream_status(me_resp)
        me_data: dict[str, Any] = me_resp.json()
        user = UserInfo(
            id=str(me_data.get("id") or login_user.get("id") or ""),
            username=str(me_data.get("username") or login_user.get("username") or clean_user),
            name=str(
                me_data.get("name")
                or me_data.get("nameZh")
                or login_user.get("name")
                or clean_user
            ),
            role=str(me_data.get("role") or login_user.get("role") or "student"),
        )

        prog_resp = await self._request(
            "GET",
            f"{self.portal_api}/user/programmes",
            headers={"Origin": self.portal_base, "Referer": f"{self.portal_base}/learn"},
        )
        self._check_upstream_status(prog_resp)
        raw_programmes = prog_resp.json()
        programmes = [
            ProgrammeInfo(
                id=str(p.get("id") or ""),
                name=str(p.get("name") or ""),
                short_name=str(p.get("shortName") or ""),
                slug=str(p.get("slug") or ""),
                launch_url=p.get("launchUrl"),
                source=str(p.get("source") or "portal"),
                school_name=str(p.get("schoolName") or ""),
            )
            for p in (raw_programmes if isinstance(raw_programmes, list) else [])
        ]

        target_prog = next(
            (p for p in programmes if p.slug.lower() == "eb" and p.launch_url),
            next((p for p in programmes if p.launch_url), None),
        )
        if target_prog is None or not target_prog.launch_url:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "No launchable learning programme found on this account",
                http_status=400,
            )

        await self.launch_programme(target_prog, user.id)
        levels, active_level_id = await self.fetch_levels()
        lessons = await self.fetch_lessons(level_id=active_level_id)

        return LoginResult(
            user=user,
            programmes=programmes,
            active_programme_id=target_prog.id,
            levels=levels,
            active_level_id=active_level_id,
            lessons=lessons,
        )

    async def _login_legacy(self, username: str, password: str) -> LoginResult:
        self.is_legacy = True
        resp = await self._request(
            "POST",
            LEGACY_LOGIN_URL,
            data={"username": username, "password": password},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self._check_upstream_status(resp, on_login=True)
        url_str = str(resp.url)
        if is_legacy_login_page(url_str, resp.text) or is_session_timeout_page(
            url_str, resp.text
        ):
            raise WisemanError(
                ErrorCode.INVALID_CREDENTIALS,
                "Invalid username or password",
                http_status=401,
            )

        parsed = urlparse(url_str)
        self.lms_base_url = f"{parsed.scheme}://{parsed.netloc}"
        self._level_activated = False
        levels, active_level_id = await self.fetch_levels()
        lessons = await self.fetch_lessons(level_id=active_level_id)

        user = UserInfo(id="", username=username, name=username, role="student")
        prog = ProgrammeInfo(
            id="legacy-eb",
            name="English Builder (Legacy)",
            short_name="EB",
            slug="eb",
            launch_url=f"{self.lms_base_url}/lms/user/secure/course/eb/select_level/",
            source="legacy",
        )
        return LoginResult(
            user=user,
            programmes=[prog],
            active_programme_id=prog.id,
            levels=levels,
            active_level_id=active_level_id,
            lessons=lessons,
        )

    async def launch_programme(
        self, programme: ProgrammeInfo, user_id: str
    ) -> None:
        if not programme.launch_url:
            raise WisemanError(
                ErrorCode.VALIDATION_ERROR,
                "Selected programme does not have a launch URL",
                http_status=400,
            )
        if programme.source == "legacy":
            parsed = urlparse(programme.launch_url)
            self.lms_base_url = f"{parsed.scheme}://{parsed.netloc}"
            self._level_activated = False
            return

        otp_resp = await self._request(
            "POST",
            f"{self.portal_api}/user/auth/otp/launch",
            json={},
            headers={
                "Origin": self.portal_base,
                "Referer": f"{self.portal_base}/learn",
                "Content-Type": "application/json",
            },
        )
        self._check_upstream_status(otp_resp)
        otp_data = otp_resp.json()
        otp = str(otp_data.get("otp") or "")
        if not otp:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "Portal did not return an OTP token for LMS launch",
                http_status=502,
                retryable=True,
            )

        params: dict[str, str] = {"otp": otp, "source": programme.source or "portal"}
        if user_id:
            params["userId"] = user_id

        sep = "&" if "?" in programme.launch_url else "?"
        launch_target = f"{programme.launch_url}{sep}{urlencode(params)}"
        lms_resp = await self._request("GET", launch_target)
        self._check_upstream_status(lms_resp)
        self._ensure_lms_alive(lms_resp)

        parsed = urlparse(str(lms_resp.url))
        if parsed.scheme and parsed.netloc:
            self.lms_base_url = f"{parsed.scheme}://{parsed.netloc}"
        self._level_activated = False

    async def fetch_levels(self) -> tuple[list[LevelInfo], str | None]:
        resp = await self._request(
            "GET",
            f"{self.lms_base_url}/lms/user/secure/course/eb/select_level/",
        )
        self._check_upstream_status(resp)
        self._ensure_lms_alive(resp)
        levels, active_level_id = parse_levels(resp.text)
        self.active_level_id = active_level_id
        self._level_activated = False
        return levels, active_level_id

    async def select_level(self, level_id: str) -> None:
        resp = await self._request(
            "GET",
            f"{self.lms_base_url}/lms/user/secure/course/eb/select_level/selectDashboard.do",
            params={"id": level_id},
        )
        self._check_upstream_status(resp)
        self._ensure_lms_alive(resp)
        self.active_level_id = level_id
        self._level_activated = True

    async def fetch_lessons(self, level_id: str | None = None) -> list[LessonItem]:
        target_level = level_id or self.active_level_id
        if target_level and (
            not self._level_activated or target_level != self.active_level_id
        ):
            await self.select_level(target_level)

        resp = await self._request(
            "GET",
            f"{self.lms_base_url}/lms/user/secure/course/eb/select_lesson/goLessonListWithLevelId.do",
            params={"month": "all"},
        )
        self._check_upstream_status(resp)
        self._ensure_lms_alive(resp)
        effective_level = target_level or ""
        return parse_lessons(resp.text, effective_level)

    async def submit_lesson_score(
        self,
        lesson_id: str,
        level_id: str,
        score: int,
        lesson_status: str,
        from_param: str = "lesson",
    ) -> SubmitResult:
        target_level = level_id or self.active_level_id
        if target_level and (
            not self._level_activated or target_level != self.active_level_id
        ):
            await self.select_level(target_level)

        select_resp = await self._request(
            "GET",
            f"{self.lms_base_url}/lms/user/secure/course/eb/select_lesson/selectLesson.do",
            params={"id": lesson_id, "from": from_param or "lesson"},
        )
        self._check_upstream_status(select_resp)
        self._ensure_lms_alive(select_resp)

        scorm_base, scorm_token = extract_scorm_token(str(select_resp.url))
        enc_token = quote(scorm_token, safe="")
        form_headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": str(select_resp.url),
        }

        ping_resp = await self._request(
            "POST",
            f"{scorm_base}ping.do",
            content=f"token={enc_token}",
            headers=form_headers,
        )
        self._check_upstream_status(ping_resp)
        ping_text = ping_resp.text.strip()
        if ping_text == "error.duplicate_login":
            raise WisemanError(
                ErrorCode.DUPLICATE_LOGIN,
                "Account logged in from another location (duplicate login)",
                http_status=409,
                retryable=False,
            )
        if ping_text == "error.not_login":
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "LMS session expired during SCORM ping",
                http_status=401,
                retryable=False,
            )
        if ping_text == "error.system_maintenance":
            raise WisemanError(
                ErrorCode.SYSTEM_MAINTENANCE,
                "Wiseman platform is under system maintenance",
                http_status=503,
                retryable=False,
            )

        init_resp = await self._request(
            "POST",
            f"{scorm_base}init.fdo",
            content=f"token={enc_token}",
            headers=form_headers,
        )
        self._check_upstream_status(init_resp)
        self._ensure_lms_alive(init_resp)

        try:
            init_cmi = init_resp.json()
        except ValueError as exc:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "SCORM init.fdo returned non-JSON response",
                http_status=502,
                retryable=True,
            ) from exc

        if not isinstance(init_cmi, dict) or init_cmi.get("wiseman_init") in (
            None,
            "undefined",
        ):
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                "SCORM initialization failed (missing wiseman_init)",
                http_status=502,
                retryable=True,
            )

        cmi_payload = build_cmi_payload(
            init_cmi=init_cmi,
            score=score,
            lesson_status=lesson_status,
        )
        serialized_data = quote(
            json.dumps(cmi_payload, ensure_ascii=False, separators=(",", ":")),
            safe="",
        )
        commit_resp = await self._request(
            "POST",
            f"{scorm_base}commit.do",
            content=f"token={enc_token}&data={serialized_data}",
            headers=form_headers,
        )
        self._check_upstream_status(commit_resp)
        self._ensure_lms_alive(commit_resp)

        commit_text = commit_resp.text.strip()
        if commit_text == "error.duplicate_login":
            raise WisemanError(
                ErrorCode.DUPLICATE_LOGIN,
                "Account logged in from another location during commit",
                http_status=409,
                retryable=False,
            )
        if commit_text == "error.not_login":
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "LMS session expired during SCORM commit",
                http_status=401,
                retryable=False,
            )
        if commit_text == "error.system_maintenance":
            raise WisemanError(
                ErrorCode.SYSTEM_MAINTENANCE,
                "Wiseman platform is under system maintenance",
                http_status=503,
                retryable=False,
            )
        if commit_resp.status_code != 200:
            raise WisemanError(
                ErrorCode.UPSTREAM_ERROR,
                f"SCORM commit.do returned HTTP {commit_resp.status_code}",
                http_status=502,
                retryable=True,
            )

        return SubmitResult(
            score=score,
            lesson_status=lesson_status,
            http_status=commit_resp.status_code,
        )

    async def logout(self) -> None:
        try:
            await self._http.get(f"{self.lms_base_url}/lms/user/logout.do")
        except Exception:
            pass
        if not self.is_legacy:
            try:
                headers = {"Origin": self.portal_base, "Referer": f"{self.portal_base}/home"}
                if self._access_token:
                    headers["Authorization"] = f"Bearer {self._access_token}"
                payload: dict[str, str] = {}
                if self._refresh_token:
                    payload["refreshToken"] = self._refresh_token
                await self._http.post(
                    f"{self.portal_api}/user/auth/logout",
                    json=payload,
                    headers=headers,
                )
            except Exception:
                pass
        self._access_token = None
        self._refresh_token = None
