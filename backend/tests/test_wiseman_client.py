"""Tests for WisemanClient level activation before lesson list fetching."""

import httpx
import pytest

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
            return httpx.Response(200, json={"ok": True})
        if url.endswith("/api/user/auth/me"):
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
        res = await client.login("stu", "pw")
    finally:
        await client.aclose()

    assert res.active_level_id == "lvl3"
    assert len(res.lessons) == 1
    assert res.lessons[0].lesson_id == "les1"
    select_idx = next(i for i, u in enumerate(seen_urls) if "selectDashboard.do" in u)
    list_idx = next(i for i, u in enumerate(seen_urls) if "goLessonListWithLevelId.do" in u)
    assert select_idx < list_idx
