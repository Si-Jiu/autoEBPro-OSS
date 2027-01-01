import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { setTheme } from "mdui/functions/setTheme.js";
import {
  ApiError,
  cancelBrowserLogin,
  cancelScoringTask,
  completeBrowserLogin,
  createScoringTask,
  fetchLessons,
  formatApiError,
  getHosting,
  getSessionStatus,
  getTaskSummary,
  loginWiseman,
  logoutWiseman,
  startBrowserLogin,
  streamTaskEvents,
} from "./api";
import { ExecutionConsole } from "./components/ExecutionConsole";
import { HeaderBar } from "./components/HeaderBar";
import { HostingPanel } from "./components/HostingPanel";
import { LessonFilters, type LessonFilterState } from "./components/LessonFilters";
import { LessonTable } from "./components/LessonTable";
import { LoginCard } from "./components/LoginCard";
import { ScoreConfigPanel } from "./components/ScoreConfigPanel";
import { VncLoginModal } from "./components/VncLoginModal";
import type {
  HostingAccount,
  LessonItem,
  LevelInfo,
  LoginResponse,
  ProgrammeInfo,
  TaskConfig,
  TaskEvent,
  TaskItemState,
  TaskSummaryResponse,
  UserInfo,
} from "./types";

const SESSION_KEY = "wiseman_ephemeral_session";
const THEME_KEY = "wiseman_theme";

const DEFAULT_FILTERS: LessonFilterState = {
  section: "main",
  query: "",
  onlyIncomplete: false,
  lowScoreEnabled: false,
  lowScoreBelow: 100,
  teachersPick: false,
  studentsPick: false,
  hideLocked: false,
};

const DEFAULT_CONFIG: TaskConfig = {
  score_mode: "fixed",
  score_fixed: 100,
  score_min: 85,
  score_max: 100,
  lesson_status: "completed",
  delay_min_sec: 1,
  delay_max_sec: 3,
  max_retries: 2,
};

export function App() {
  const [dark, setDark] = useState<boolean>(() => {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "dark" || saved === "light") return saved === "dark";
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  });

  useEffect(() => {
    setTheme(dark ? "dark" : "light");
    localStorage.setItem(THEME_KEY, dark ? "dark" : "light");
  }, [dark]);

  const [sessionToken, setSessionToken] = useState<string | null>(() =>
    sessionStorage.getItem(SESSION_KEY)
  );
  const [restoring, setRestoring] = useState<boolean>(() =>
    Boolean(sessionStorage.getItem(SESSION_KEY))
  );
  const [loginLoading, setLoginLoading] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [vncSession, setVncSession] = useState<{
    id: string;
    wsPath: string;
    expiresIn: number;
  } | null>(null);
  const [vncCompleting, setVncCompleting] = useState(false);
  const loginInFlightRef = useRef(false);
  const completeInFlightRef = useRef(false);
  const loginAbortRef = useRef<AbortController | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [view, setView] = useState<"score" | "hosting">("score");
  const [hosting, setHosting] = useState<HostingAccount | null>(null);

  const [user, setUser] = useState<UserInfo | null>(null);
  const [programmes, setProgrammes] = useState<ProgrammeInfo[]>([]);
  const [activeProgrammeId, setActiveProgrammeId] = useState<string | null>(null);
  const [levels, setLevels] = useState<LevelInfo[]>([]);
  const [activeLevelId, setActiveLevelId] = useState<string | null>(null);
  const [lessons, setLessons] = useState<LessonItem[]>([]);
  const [loadingLessons, setLoadingLessons] = useState(false);

  const [filters, setFilters] = useState<LessonFilterState>(DEFAULT_FILTERS);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [config, setConfig] = useState<TaskConfig>(DEFAULT_CONFIG);

  const [task, setTask] = useState<TaskSummaryResponse | null>(null);
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const sseAbortRef = useRef<AbortController | null>(null);

  const clearSessionState = useCallback((message?: string) => {
    sseAbortRef.current?.abort();
    sseAbortRef.current = null;
    sessionStorage.removeItem(SESSION_KEY);
    setSessionToken(null);
    setUser(null);
    setProgrammes([]);
    setActiveProgrammeId(null);
    setLevels([]);
    setActiveLevelId(null);
    setLessons([]);
    setSelectedIds(new Set());
    setTask(null);
    setEvents([]);
    setBannerError(null);
    setHosting(null);
    setView("score");
    if (message) setLoginError(message);
  }, []);

  const attachTaskStream = useCallback(
    async (tok: string, taskId: string) => {
      sseAbortRef.current?.abort();
      const ctrl = new AbortController();
      sseAbortRef.current = ctrl;
      setEvents([]);

      try {
        await streamTaskEvents(
          taskId,
          tok,
          (ev) => {
            setEvents((prev) =>
              prev.some((x) => x.seq === ev.seq) ? prev : [...prev, ev]
            );

            setTask((prev) => {
              if (!prev) return prev;
              const items = prev.items.map((it) => {
                if (it.lesson_id !== ev.lesson_id) return it;
                if (ev.type === "item_waiting") return { ...it, status: "waiting" as const };
                if (ev.type === "item_started") return { ...it, status: "running" as const };
                if (ev.type === "item_succeeded") {
                  return {
                    ...it,
                    status: "succeeded" as const,
                    submitted_score: Number(ev.data.score ?? it.submitted_score ?? 0),
                  };
                }
                if (ev.type === "item_failed") {
                  return {
                    ...it,
                    status: "failed" as const,
                    error_code: String(ev.data.error_code ?? "ERR"),
                    error_message: ev.message,
                  };
                }
                return it;
              });

              const nextStatus =
                ev.type === "task_finished"
                  ? "completed"
                  : ev.type === "task_cancelled"
                    ? "cancelled"
                    : ev.type === "task_failed"
                      ? "failed"
                      : prev.status;

              const succeeded = items.filter((i) => i.status === "succeeded").length;
              const failed = items.filter((i) => i.status === "failed").length;
              const skipped = items.filter((i) => i.status === "skipped").length;

              return {
                ...prev,
                status: nextStatus,
                items,
                succeeded,
                failed,
                skipped,
                completed: succeeded + failed + skipped,
              };
            });
          },
          ctrl.signal
        );

        const finalSummary = await getTaskSummary(tok, taskId);
        setTask(finalSummary);
        setEvents(finalSummary.events);

        if (
          finalSummary.status === "completed" ||
          finalSummary.status === "cancelled"
        ) {
          try {
            const refreshed = await fetchLessons(tok);
            setLevels(refreshed.levels);
            setActiveLevelId(refreshed.active_level_id);
            setLessons(refreshed.lessons);
          } catch {
            // Non-fatal refresh error
          }
        } else if (finalSummary.status === "failed") {
          const lastFailed = [...finalSummary.items]
            .reverse()
            .find((it) => it.status === "failed");
          if (lastFailed?.error_code) {
            setBannerError(
              formatApiError(
                new ApiError(
                  lastFailed.error_code,
                  lastFailed.error_message || "任务执行失败",
                  400
                )
              )
            );
          } else {
            const lastErrEvt = [...finalSummary.events]
              .reverse()
              .find((ev) => ev.type === "task_failed" || ev.type === "item_failed");
            setBannerError(lastErrEvt?.message || "批量提交任务异常中止");
          }
        }
      } catch (err) {
        if (ctrl.signal.aborted) return;
        if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
          clearSessionState(formatApiError(err));
          return;
        }
        try {
          const fallback = await getTaskSummary(tok, taskId);
          setTask(fallback);
          setEvents(fallback.events);
        } catch {
          setBannerError(formatApiError(err));
        }
      }
    },
    [clearSessionState]
  );

  // Restore session on page reload if token exists in sessionStorage
  useEffect(() => {
    if (!sessionToken || user) {
      setRestoring(false);
      return;
    }

    let active = true;
    (async () => {
      try {
        const status = await getSessionStatus(sessionToken);
        if (!active) return;
        const lessonData = await fetchLessons(sessionToken);
        if (!active) return;
        setUser(status.user);
        setProgrammes(status.programmes);
        setActiveProgrammeId(status.active_programme_id);
        setLevels(lessonData.levels);
        setActiveLevelId(lessonData.active_level_id);
        setLessons(lessonData.lessons);

        if (status.active_task_id) {
          const summary = await getTaskSummary(sessionToken, status.active_task_id);
          if (!active) return;
          setTask(summary);
          void attachTaskStream(sessionToken, status.active_task_id);
        }
      } catch {
        if (active) clearSessionState();
      } finally {
        if (active) setRestoring(false);
      }
    })();

    return () => {
      active = false;
    };
  }, [sessionToken, user, attachTaskStream, clearSessionState]);

  // Keep hosting status in sync so needs_reauth is visible on the main view.
  useEffect(() => {
    if (!sessionToken || !user) {
      setHosting(null);
      return;
    }
    let active = true;
    getHosting(sessionToken)
      .then((res) => {
        if (!active) return;
        setHosting(res.hosting);
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
          clearSessionState(formatApiError(err));
        }
        // Non-session errors are non-fatal; keep the last known status.
      });
    return () => {
      active = false;
    };
  }, [sessionToken, user, view, clearSessionState]);

  useEffect(() => {
    return () => {
      sseAbortRef.current?.abort();
      loginAbortRef.current?.abort();
    };
  }, []);

  const applyLoginResponse = useCallback((res: LoginResponse) => {
    sessionStorage.setItem(SESSION_KEY, res.session_token);
    setSessionToken(res.session_token);
    setUser(res.user);
    setProgrammes(res.programmes);
    setActiveProgrammeId(res.active_programme_id);
    setLevels(res.levels);
    setActiveLevelId(res.active_level_id);
    setLessons(res.lessons);
    setSelectedIds(new Set());
    setTask(null);
    setEvents([]);
    setFilters(DEFAULT_FILTERS);
  }, []);

  const handleLogin = async (username: string, password: string) => {
    if (loginInFlightRef.current) return;
    loginInFlightRef.current = true;
    setLoginLoading(true);
    setLoginError(null);
    let keepLoadingForVnc = false;
    try {
      const started = await startBrowserLogin(username);
      if (started.mode === "legacy") {
        const res = await loginWiseman(username, password);
        applyLoginResponse(res);
        return;
      }

      keepLoadingForVnc = true;
      setVncSession({
        id: started.session_id,
        wsPath: started.ws_path,
        expiresIn: started.expires_in,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setLoginError(formatApiError(err));
    } finally {
      loginInFlightRef.current = false;
      if (!keepLoadingForVnc) setLoginLoading(false);
    }
  };

  const handleCompleteVncLogin = async () => {
    const current = vncSession;
    if (!current || completeInFlightRef.current) return;
    completeInFlightRef.current = true;
    setVncCompleting(true);
    setLoginError(null);
    const controller = new AbortController();
    loginAbortRef.current = controller;
    try {
      const res = await completeBrowserLogin(current.id, controller.signal);
      applyLoginResponse(res);
      setVncSession(null);
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setLoginError(formatApiError(err));
      }
      setVncSession(null);
    } finally {
      if (loginAbortRef.current === controller) {
        loginAbortRef.current = null;
      }
      completeInFlightRef.current = false;
      setVncCompleting(false);
      setLoginLoading(false);
    }
  };

  const handleCancelVncLogin = () => {
    const current = vncSession;
    if (!current) return;
    loginAbortRef.current?.abort();
    loginAbortRef.current = null;
    completeInFlightRef.current = false;
    void cancelBrowserLogin(current.id).catch(() => {});
    setVncSession(null);
    setVncCompleting(false);
    setLoginLoading(false);
  };

  const handleLogout = async () => {
    if (sessionToken) {
      try {
        await logoutWiseman(sessionToken);
      } catch {
        // Ignore upstream logout errors
      }
    }
    clearSessionState();
  };

  const handleRelogin = useCallback(async () => {
    // Invalidate the old local server session before clearing local state.
    // The backend skips upstream logout for hosted accounts.
    if (sessionToken) {
      await logoutWiseman(sessionToken).catch(() => {});
    }
    clearSessionState("请重新登录以恢复托管");
  }, [sessionToken, clearSessionState]);

  const reloadLessons = async (opts: { levelId?: string; programmeId?: string } = {}) => {
    if (!sessionToken) return;
    setLoadingLessons(true);
    setBannerError(null);
    try {
      const res = await fetchLessons(sessionToken, opts);
      setLevels(res.levels);
      setActiveLevelId(res.active_level_id);
      if (opts.programmeId) setActiveProgrammeId(opts.programmeId);
      setLessons(res.lessons);
      setSelectedIds(new Set());
    } catch (err) {
      if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
        clearSessionState(formatApiError(err));
        return;
      }
      setBannerError(formatApiError(err));
    } finally {
      setLoadingLessons(false);
    }
  };

  const sectionCounts = useMemo(() => {
    const counts: Record<string, number> = { main: 0 };
    for (const l of lessons) {
      counts[l.section] = (counts[l.section] || 0) + 1;
    }
    return counts;
  }, [lessons]);

  const filteredLessons = useMemo(() => {
    const q = filters.query.trim().toLowerCase();
    return lessons.filter((l) => {
      if (l.section !== filters.section) return false;
      if (filters.hideLocked && l.status === "locked") return false;
      if (filters.onlyIncomplete || filters.lowScoreEnabled) {
        const matchIncomplete =
          filters.onlyIncomplete &&
          (l.status === "new" || l.status === "incomplete");
        const matchLowScore =
          filters.lowScoreEnabled &&
          l.score !== null &&
          l.score < filters.lowScoreBelow;
        if (!matchIncomplete && !matchLowScore) {
          return false;
        }
      }
      if (filters.teachersPick || filters.studentsPick) {
        const matchCat =
          (filters.teachersPick && l.category === "teachers_pick") ||
          (filters.studentsPick && l.category === "students_pick");
        if (!matchCat) return false;
      }
      if (q) {
        const hay = `${l.theme} ${l.module} ${l.title}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [lessons, filters]);

  const filteredSelectableIds = useMemo(
    () =>
      filteredLessons
        .filter((l) => l.selectable && l.lesson_id)
        .map((l) => l.lesson_id as string),
    [filteredLessons]
  );

  const taskItemsById = useMemo(() => {
    const map: Record<string, TaskItemState> = {};
    if (task) {
      for (const item of task.items) {
        map[item.lesson_id] = item;
      }
    }
    return map;
  }, [task]);

  const taskRunning = task?.status === "queued" || task?.status === "running";
  const hostingNeedsReauth = Boolean(
    hosting && (hosting.reauth_required || hosting.status === "needs_reauth")
  );

  const handleToggleOne = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleSelectAllFiltered = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of filteredSelectableIds) next.add(id);
      return next;
    });
  };

  const handleSelectAllIncomplete = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const l of lessons) {
        if (
          l.section === filters.section &&
          l.selectable &&
          l.lesson_id &&
          (l.status === "new" || l.status === "incomplete")
        ) {
          next.add(l.lesson_id);
        }
      }
      return next;
    });
  };

  const handleStartTask = async () => {
    if (!sessionToken || selectedIds.size === 0) return;
    setBannerError(null);
    const targets = lessons
      .filter((l) => l.lesson_id && selectedIds.has(l.lesson_id))
      .map((l) => ({
        lesson_id: l.lesson_id as string,
        level_id: l.level_id || activeLevelId || "",
        title: l.title,
        from_param: l.from_param || "lesson",
        section: l.section || "main",
      }));

    try {
      const created = await createScoringTask(sessionToken, targets, config);
      setTask(created);
      void attachTaskStream(sessionToken, created.task_id);
    } catch (err) {
      if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
        clearSessionState(formatApiError(err));
        return;
      }
      setBannerError(formatApiError(err));
    }
  };

  const handleCancelTask = async () => {
    if (!sessionToken || !task) return;
    try {
      await cancelScoringTask(sessionToken, task.task_id);
    } catch (err) {
      setBannerError(formatApiError(err));
    }
  };

  if (restoring) {
    return (
      <div className="md3-surface-page flex items-center justify-center text-sm">
        正在恢复会话...
      </div>
    );
  }

  if (!sessionToken || !user) {
    return (
      <>
        <LoginCard
          loading={loginLoading}
          error={loginError}
          dark={dark}
          onToggleTheme={() => setDark((d) => !d)}
          onSubmit={handleLogin}
        />
        {vncSession && (
          <VncLoginModal
            wsPath={vncSession.wsPath}
            expiresIn={vncSession.expiresIn}
            completing={vncCompleting}
            onComplete={() => void handleCompleteVncLogin()}
            onCancel={handleCancelVncLogin}
          />
        )}
      </>
    );
  }

  return (
    <div className="md3-surface-page">
      <HeaderBar
        user={user}
        programmes={programmes}
        activeProgrammeId={activeProgrammeId}
        levels={levels}
        activeLevelId={activeLevelId}
        loadingLessons={loadingLessons}
        taskRunning={taskRunning}
        view={view}
        dark={dark}
        hostingNeedsReauth={hostingNeedsReauth}
        onViewChange={setView}
        onToggleTheme={() => setDark((d) => !d)}
        onProgrammeChange={(pid) => void reloadLessons({ programmeId: pid })}
        onLevelChange={(lid) => void reloadLessons({ levelId: lid })}
        onRefresh={() => void reloadLessons({ levelId: activeLevelId || undefined })}
        onLogout={() => void handleLogout()}
        onRelogin={() => void handleRelogin()}
      />

      <main className="max-w-7xl mx-auto px-4 sm:px-6 py-5 space-y-4">
        {hostingNeedsReauth && view === "score" && (
          <div role="alert" className="md3-alert-error flex-wrap">
            <mdui-icon-error-outline style={{ fontSize: "1.125rem", flexShrink: 0 }} />
            <span className="flex-1 min-w-[12rem]">
              账号托管登录凭证已失效，自动托管已暂停，请重新登录以恢复托管。
            </span>
            <mdui-button variant="filled" onClick={() => void handleRelogin()}>
              <mdui-icon-login slot="icon" />
              重新登录并恢复托管
            </mdui-button>
          </div>
        )}

        {bannerError && (
          <div role="alert" className="md3-alert-error">
            <mdui-icon-error-outline style={{ fontSize: "1.125rem", flexShrink: 0 }} />
            <span>{bannerError}</span>
          </div>
        )}

        {view === "hosting" ? (
          <HostingPanel
            sessionToken={sessionToken}
            onSessionExpired={(message) => clearSessionState(message)}
            onRelogin={() => void handleRelogin()}
          />
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
            <div className="lg:col-span-8 space-y-4">
              <LessonFilters
                filters={filters}
                sectionCounts={sectionCounts}
                filteredSelectableCount={filteredSelectableIds.length}
                selectedCount={selectedIds.size}
                disabled={taskRunning}
                onChange={setFilters}
                onSelectAllFiltered={handleSelectAllFiltered}
                onSelectAllIncomplete={handleSelectAllIncomplete}
                onClearSelection={() => setSelectedIds(new Set())}
              />

              <LessonTable
                lessons={filteredLessons}
                selectedIds={selectedIds}
                taskItemsById={taskItemsById}
                disabled={taskRunning}
                onToggleOne={handleToggleOne}
              />
            </div>

            <div className="lg:col-span-4 space-y-4 lg:sticky lg:top-20">
              <ScoreConfigPanel
                config={config}
                selectedCount={selectedIds.size}
                running={taskRunning}
                onChange={setConfig}
                onStart={() => void handleStartTask()}
                onCancel={() => void handleCancelTask()}
              />

              <ExecutionConsole task={task} events={events} />
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default App;
