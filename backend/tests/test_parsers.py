"""Unit tests for HTML level and lesson parsers."""

from app.parsers import (
    is_legacy_login_page,
    is_session_timeout_page,
    parse_lessons,
    parse_levels,
)


LEVELS_HTML = """
<html><body>
<div class="levels-grid">
  <a class="level-option" data-active="true" href="/lms/user/secure/course/eb/select_level/selectDashboard.do?id=lvl3">
    <div class="level-body"><h4>EB Level 3</h4></div>
  </a>
  <a class="level-option" data-active="false" href="/lms/user/secure/course/eb/select_level/selectDashboard.do?id=lvl4">
    <div class="level-body"><h4>EB Level 4</h4></div>
  </a>
</div>
</body></html>
"""

LESSONS_HTML = """
<html><body>
<section>
  <table>
    <thead><tr><th></th><th>Release</th><th>Title</th><th>Status</th><th>Score</th><th>Expiry</th></tr></thead>
    <tbody>
      <tr>
        <td><i class="wmi" title="Teacher’s Pick">teachers_pick</i></td>
        <td><span>14 Sep (Mon)</span></td>
        <td>
          <div><span>Social Issues</span><span> / </span><span>Mental Health</span></div>
          <div><a class="popup" data-id="id_comp" data-from="lesson">Lesson One - Listening</a></div>
        </td>
        <td><span><i class="wmi" title="Completed">completed</i></span></td>
        <td><span>100</span></td>
        <td><span>30 Jun (Wed)</span></td>
      </tr>
      <tr>
        <td><i class="wmi" title="Student’s Pick">students_pick</i></td>
        <td><span>30 Nov (Mon)</span></td>
        <td>
          <div><span>Technology</span><span> / </span><span>AI Today</span></div>
          <div><a class="popup" data-id="id_new" data-from="lesson">Lesson Two - Reading</a></div>
        </td>
        <td><span><i class="wmi" title="New">new</i></span></td>
        <td><span>-</span></td>
        <td><span>30 Jun (Wed)</span></td>
      </tr>
      <tr>
        <td><i class="wmi" title="Student’s Pick">students_pick</i></td>
        <td><span>-</span></td>
        <td>
          <div><span>Technology</span><span> / </span><span>AI Today</span></div>
          <div><div>Lesson Three - Writing</div></div>
        </td>
        <td><span><i class="wmi" title="Locked: Complete Teacher’s Pick first">locked</i></span></td>
        <td><span>-</span></td>
        <td><span>-</span></td>
      </tr>
    </tbody>
  </table>
</section>
<h3 class="section-heading">Extended Speaking</h3>
<section>
  <table>
    <tbody>
      <tr>
        <td>
          <div><span>Hot Issues</span><span> / </span><span>Hot Issue 1</span></div>
          <div><a class="popup" data-id="id_speak" data-from="lesson">Speaking Task</a></div>
        </td>
        <td><i class="wmi" title="New">new</i></td>
      </tr>
    </tbody>
  </table>
</section>
<h3 class="section-heading">Extended Writing</h3>
<section>
  <table>
    <tbody>
      <tr>
        <td>
          <div><span>Hot Issues</span><span> / </span><span>Hot Issue 2</span></div>
          <div><a class="popup" data-id="id_write" data-from="lesson">Writing Task</a></div>
        </td>
        <td><i class="wmi" title="Incomplete">incomplete</i></td>
      </tr>
    </tbody>
  </table>
</section>
</body></html>
"""


def test_parse_levels_detects_active_and_fallback() -> None:
    levels, active_id = parse_levels(LEVELS_HTML)
    assert len(levels) == 2
    assert active_id == "lvl3"
    assert levels[0].name == "EB Level 3"
    assert levels[0].active is True
    assert levels[1].id == "lvl4"
    assert levels[1].active is False

    single_html = '<a class="level-option" href="selectDashboard.do?id=only1"><h4>EB Level 1</h4></a>'
    levels2, active2 = parse_levels(single_html)
    assert len(levels2) == 1
    assert active2 == "only1"
    assert levels2[0].active is True


def test_parse_lessons_main_and_extended_sections() -> None:
    items = parse_lessons(LESSONS_HTML, "lvl3")
    assert len(items) == 5

    comp, new_item, locked, speak, write = items
    assert comp.section == "main"
    assert comp.lesson_id == "id_comp"
    assert comp.category == "teachers_pick"
    assert comp.theme == "Social Issues"
    assert comp.module == "Mental Health"
    assert comp.title == "Lesson One - Listening"
    assert comp.status == "completed"
    assert comp.score == 100
    assert comp.selectable is True

    assert new_item.lesson_id == "id_new"
    assert new_item.category == "students_pick"
    assert new_item.status == "new"
    assert new_item.score is None
    assert new_item.selectable is True

    assert locked.lesson_id is None
    assert locked.status == "locked"
    assert locked.status_detail == "Locked: Complete Teacher’s Pick first"
    assert locked.selectable is False

    assert speak.section == "extended_speaking"
    assert speak.lesson_id == "id_speak"
    assert speak.selectable is True

    assert write.section == "extended_writing"
    assert write.lesson_id == "id_write"
    assert write.status == "incomplete"


def test_timeout_and_legacy_login_detection() -> None:
    assert is_session_timeout_page("https://lms1.wiseman.com.hk/lms/session_timeout.shtml", "")
    assert is_session_timeout_page("https://lms1.wiseman.com.hk/", "<h2>Session Timeout</h2><p>Please login again.</p>")
    assert not is_session_timeout_page("https://lms1.wiseman.com.hk/lms/user/secure/", "<html>Lesson List</html>")
    assert is_legacy_login_page("https://2021-lms1.wiseman.com.hk/lms/user/login.do", "")
    assert is_legacy_login_page("https://lms1.wiseman.com.hk/", '<form id="loginform" action="/lms/user/login.do">')
