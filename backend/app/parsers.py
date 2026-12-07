"""HTML parsers for Wiseman LMS level selection and lesson list pages."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, Tag

from .models import LessonItem, LevelInfo


def is_session_timeout_page(url: str, html: str) -> bool:
    lower_url = url.lower()
    if "session_timeout" in lower_url:
        return True
    lower_html = html.lower()
    return "session timeout" in lower_html and "please login again" in lower_html


def is_legacy_login_page(url: str, html: str) -> bool:
    lower_url = url.lower()
    if "/lms/user/login" in lower_url or lower_url.rstrip("/").endswith("/lms/user"):
        return True
    return 'action="/lms/user/login.do"' in html or 'id="loginform"' in html


def _clean_text(node: Tag | None) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def _extract_id_from_href(href: str) -> str:
    if not href:
        return ""
    parsed = urlparse(href)
    qs = parse_qs(parsed.query)
    if "id" in qs and qs["id"]:
        return qs["id"][0]
    m = re.search(r"[?&]id=([^&]+)", href)
    return m.group(1) if m else ""


def parse_levels(html: str) -> tuple[list[LevelInfo], str | None]:
    """Parse available EB levels and the currently active level ID."""
    soup = BeautifulSoup(html, "html.parser")
    levels: list[LevelInfo] = []
    active_level_id: str | None = None

    for anchor in soup.select("a.level-option"):
        href = str(anchor.get("href") or "")
        level_id = _extract_id_from_href(href)
        if not level_id:
            continue
        title_el = anchor.select_one("h4")
        name = _clean_text(title_el) or level_id
        is_active = str(anchor.get("data-active") or "").lower() == "true"
        if is_active and active_level_id is None:
            active_level_id = level_id
        levels.append(LevelInfo(id=level_id, name=name, active=is_active))

    if levels and active_level_id is None:
        active_level_id = levels[0].id
        levels[0].active = True

    return levels, active_level_id


def _parse_theme_module(cell: Tag) -> tuple[str, str]:
    divs = cell.find_all("div", recursive=False)
    if not divs:
        return "", ""
    spans = divs[0].find_all("span")
    texts = [_clean_text(s) for s in spans if _clean_text(s) and _clean_text(s) != "/"]
    if len(texts) >= 2:
        return texts[0], texts[1]
    if len(texts) == 1:
        return texts[0], ""
    raw = _clean_text(divs[0])
    if "/" in raw:
        parts = [p.strip() for p in raw.split("/", 1)]
        return parts[0], parts[1]
    return raw, ""


def _parse_status(cell: Tag | None) -> tuple[str, str]:
    if cell is None:
        return "", ""
    icon = cell.select_one("i.wmi") or cell.find("i")
    if icon is None:
        return _clean_text(cell).lower(), ""
    status = _clean_text(icon).lower()
    detail = str(icon.get("title") or "").strip()
    return status, detail


def _parse_score(cell: Tag | None) -> tuple[int | None, str]:
    if cell is None:
        return None, "-"
    raw = _clean_text(cell) or "-"
    try:
        return int(raw), raw
    except ValueError:
        try:
            return round(float(raw)), raw
        except ValueError:
            return None, raw


def _section_for_table(table: Tag, table_index: int) -> str:
    if table_index == 0:
        return "main"
    section_tag = table.find_parent("section")
    if section_tag is not None:
        prev_h3 = section_tag.find_previous_sibling("h3", class_="section-heading")
        if prev_h3 is not None:
            heading = _clean_text(prev_h3).lower()
            if "speaking" in heading:
                return "extended_speaking"
            if "writing" in heading:
                return "extended_writing"
            return re.sub(r"[^a-z0-9]+", "_", heading).strip("_") or f"section_{table_index}"
    return f"section_{table_index}"


def parse_lessons(html: str, level_id: str) -> list[LessonItem]:
    """Parse main and extended lesson tables from select_lesson HTML."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[LessonItem] = []

    for table_idx, table in enumerate(soup.select("table")):
        section = _section_for_table(table, table_idx)
        tbody = table.find("tbody") or table
        for row in tbody.find_all("tr", recursive=False):
            cells = row.find_all("td", recursive=False)
            if not cells:
                continue

            if len(cells) >= 5:
                cat_icon = cells[0].select_one("i.wmi") or cells[0].find("i")
                category = _clean_text(cat_icon)
                release_date = _clean_text(cells[1])
                lesson_cell = cells[2]
                status, status_detail = _parse_status(cells[3])
                score, score_text = _parse_score(cells[4])
                expiry_date = _clean_text(cells[5]) if len(cells) >= 6 else ""
            elif len(cells) == 2:
                category = ""
                release_date = ""
                lesson_cell = cells[0]
                status, status_detail = _parse_status(cells[1])
                score, score_text = None, "-"
                expiry_date = ""
            else:
                continue

            theme, module = _parse_theme_module(lesson_cell)
            link = lesson_cell.select_one("a.popup[data-id]")
            if link is not None:
                lesson_id = str(link.get("data-id") or "").strip() or None
                from_param = str(link.get("data-from") or "lesson").strip() or "lesson"
                title = _clean_text(link)
            else:
                lesson_id = None
                from_param = "lesson"
                divs = lesson_cell.find_all("div", recursive=False)
                title = _clean_text(divs[1]) if len(divs) >= 2 else _clean_text(lesson_cell)

            if not title:
                continue

            selectable = bool(lesson_id) and status != "locked"
            items.append(
                LessonItem(
                    lesson_id=lesson_id,
                    level_id=level_id,
                    section=section,
                    category=category,
                    theme=theme,
                    module=module,
                    title=title,
                    status=status,
                    status_detail=status_detail,
                    score=score,
                    score_text=score_text,
                    release_date=release_date,
                    expiry_date=expiry_date,
                    from_param=from_param,
                    selectable=selectable,
                )
            )

    return items
