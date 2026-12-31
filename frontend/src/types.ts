export interface UserInfo {
  id: string;
  username: string;
  name: string;
  role: string;
}

export interface ProgrammeInfo {
  id: string;
  name: string;
  short_name: string;
  slug: string;
  launch_url: string | null;
  source: string;
  school_name: string;
}

export interface LevelInfo {
  id: string;
  name: string;
  active: boolean;
}

export interface LessonItem {
  lesson_id: string | null;
  level_id: string;
  section: string;
  category: string;
  theme: string;
  module: string;
  title: string;
  status: string;
  status_detail: string;
  score: number | null;
  score_text: string;
  release_date: string;
  expiry_date: string;
  from_param: string;
  selectable: boolean;
}

export type BrowserStartResponse =
  | { mode: "legacy" }
  | {
      mode: "vnc";
      session_id: string;
      ws_path: string;
      expires_in: number;
    };

export interface LoginResponse {
  session_token: string;
  expires_in: number;
  user: UserInfo;
  programmes: ProgrammeInfo[];
  active_programme_id: string | null;
  levels: LevelInfo[];
  active_level_id: string | null;
  lessons: LessonItem[];
}

export interface SessionStatusResponse {
  authenticated: boolean;
  expires_in: number;
  user: UserInfo;
  programmes: ProgrammeInfo[];
  active_programme_id: string | null;
  levels: LevelInfo[];
  active_level_id: string | null;
  active_task_id: string | null;
}

export interface LessonsResponse {
  levels: LevelInfo[];
  active_level_id: string | null;
  lessons: LessonItem[];
}

export interface TaskLessonTarget {
  lesson_id: string;
  level_id: string;
  title: string;
  from_param: string;
  section: string;
}

export interface TaskConfig {
  score_mode: "fixed" | "random";
  score_fixed: number;
  score_min: number;
  score_max: number;
  lesson_status: "completed" | "incomplete";
  delay_min_sec: number;
  delay_max_sec: number;
  max_retries: number;
}

export interface TaskItemState {
  lesson_id: string;
  level_id: string;
  title: string;
  from_param: string;
  section: string;
  status: "pending" | "waiting" | "running" | "succeeded" | "failed" | "skipped";
  attempts: number;
  submitted_score: number | null;
  lesson_status: string | null;
  error_code: string | null;
  error_message: string | null;
}

export interface TaskEvent {
  seq: number;
  timestamp: string;
  type: string;
  message: string;
  lesson_id: string | null;
  data: Record<string, unknown>;
}

export interface TaskSummaryResponse {
  task_id: string;
  status: "queued" | "running" | "completed" | "cancelled" | "failed";
  total: number;
  completed: number;
  succeeded: number;
  failed: number;
  skipped: number;
  items: TaskItemState[];
  events: TaskEvent[];
}

export interface HostingRunCounts {
  total: number;
  succeeded: number;
  failed: number;
  skipped: number;
}

export interface HostingRun {
  id: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  total: number;
  succeeded: number;
  failed: number;
  skipped: number;
  message: string;
}

export interface HostingAccount {
  enabled: boolean;
  status: "paused" | "needs_reauth" | "running" | "idle";
  reauth_required: boolean;
  score_min: number;
  score_max: number;
  schedule: string;
  timezone: string;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_status: string;
  last_run_message: string;
  last_run_counts: HostingRunCounts | null;
  runs: HostingRun[];
}

export interface HostingStatusResponse {
  hosting: HostingAccount | null;
}

export interface HostingUpdate {
  enabled: boolean;
  score_min: number;
  score_max: number;
}
