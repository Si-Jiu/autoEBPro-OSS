"""Pydantic request, response, and task state models."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=256)
    password: str = Field(..., min_length=1, max_length=256)
    turnstile_token: str | None = Field(default=None, max_length=4096)
    turnstile_status: Literal["success", "error", "expired", "timeout"] | None = None
    turnstile_error_code: str | None = Field(default=None, max_length=128)


class BrowserStartRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=256)


class UserInfo(BaseModel):
    id: str = ""
    username: str = ""
    name: str = ""
    role: str = "student"


class ProgrammeInfo(BaseModel):
    id: str
    name: str
    short_name: str = ""
    slug: str = ""
    launch_url: str | None = None
    source: str = "portal"
    school_name: str = ""


class LevelInfo(BaseModel):
    id: str
    name: str
    active: bool = False


class LessonItem(BaseModel):
    lesson_id: str | None = None
    level_id: str = ""
    section: str = "main"
    category: str = ""
    theme: str = ""
    module: str = ""
    title: str
    status: str = ""
    status_detail: str = ""
    score: int | None = None
    score_text: str = "-"
    release_date: str = ""
    expiry_date: str = ""
    from_param: str = "lesson"
    selectable: bool = False


class BrowserStartResponse(BaseModel):
    mode: Literal["legacy", "vnc"]
    session_id: str | None = None
    ws_path: str | None = None
    expires_in: int | None = None


class LoginResponse(BaseModel):
    session_token: str
    expires_in: int
    user: UserInfo
    programmes: list[ProgrammeInfo]
    active_programme_id: str | None = None
    levels: list[LevelInfo]
    active_level_id: str | None = None
    lessons: list[LessonItem]


class SessionStatusResponse(BaseModel):
    authenticated: bool
    expires_in: int
    user: UserInfo
    programmes: list[ProgrammeInfo]
    active_programme_id: str | None = None
    levels: list[LevelInfo]
    active_level_id: str | None = None
    active_task_id: str | None = None


class LessonsResponse(BaseModel):
    levels: list[LevelInfo]
    active_level_id: str | None = None
    lessons: list[LessonItem]


class TaskLessonTarget(BaseModel):
    lesson_id: str = Field(..., min_length=1)
    level_id: str = ""
    title: str = ""
    from_param: str = "lesson"
    section: str = "main"


class TaskConfig(BaseModel):
    score_mode: Literal["fixed", "random"] = "fixed"
    score_fixed: int = Field(default=100, ge=0, le=100)
    score_min: int = Field(default=85, ge=0, le=100)
    score_max: int = Field(default=100, ge=0, le=100)
    lesson_status: Literal["completed", "incomplete"] = "completed"
    delay_min_sec: float = Field(default=1.0, ge=0.0, le=3600.0)
    delay_max_sec: float = Field(default=3.0, ge=0.0, le=3600.0)
    max_retries: int = Field(default=2, ge=0, le=5)

    @model_validator(mode="after")
    def _normalize_ranges(self) -> "TaskConfig":
        if self.score_min > self.score_max:
            self.score_min, self.score_max = self.score_max, self.score_min
        if self.delay_min_sec > self.delay_max_sec:
            self.delay_min_sec, self.delay_max_sec = self.delay_max_sec, self.delay_min_sec
        return self


class TaskCreateRequest(BaseModel):
    lessons: list[TaskLessonTarget] = Field(..., min_length=1, max_length=500)
    config: TaskConfig = Field(default_factory=TaskConfig)


class TaskItemState(BaseModel):
    lesson_id: str
    level_id: str = ""
    title: str = ""
    from_param: str = "lesson"
    section: str = "main"
    status: Literal["pending", "waiting", "running", "succeeded", "failed", "skipped"] = "pending"
    attempts: int = 0
    submitted_score: int | None = None
    lesson_status: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class TaskEvent(BaseModel):
    seq: int
    timestamp: str
    type: str
    message: str
    lesson_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class TaskSummaryResponse(BaseModel):
    task_id: str
    status: Literal["queued", "running", "completed", "cancelled", "failed"]
    total: int
    completed: int
    succeeded: int
    failed: int
    skipped: int
    items: list[TaskItemState]
    events: list[TaskEvent]


class HostingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    score_min: int = Field(..., ge=0, le=100)
    score_max: int = Field(..., ge=0, le=100)

    @model_validator(mode="after")
    def _validate_score_range(self) -> "HostingUpdateRequest":
        if self.score_min > self.score_max:
            raise ValueError("score_min must be less than or equal to score_max")
        return self


class HostingRunCounts(BaseModel):
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0


class HostingRunView(BaseModel):
    id: str
    started_at: str
    finished_at: str | None = None
    status: str
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    message: str = ""


class HostingAccountView(BaseModel):
    enabled: bool
    status: Literal["paused", "needs_reauth", "running", "idle"]
    reauth_required: bool
    score_min: int
    score_max: int
    schedule: str
    timezone: str
    next_run_at: str | None = None
    last_run_at: str | None = None
    last_run_status: str = ""
    last_run_message: str = ""
    last_run_counts: HostingRunCounts | None = None
    runs: list[HostingRunView] = Field(default_factory=list)


class HostingStatusResponse(BaseModel):
    hosting: HostingAccountView | None = None
