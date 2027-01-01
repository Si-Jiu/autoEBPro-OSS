import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  deleteHosting,
  formatApiError,
  getHosting,
  runHostingNow,
  updateHosting,
} from "../api";
import type { HostingAccount } from "../types";
import { MduiTextField } from "./MduiControls";

interface HostingPanelProps {
  sessionToken: string;
  onSessionExpired: (message: string) => void;
  onRelogin: () => void;
}

const DEFAULT_SCORE_MIN = 85;
const DEFAULT_SCORE_MAX = 100;

function formatTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function accountStatusLabel(hosting: HostingAccount | null): string {
  if (!hosting) return "未开启";
  switch (hosting.status) {
    case "paused":
      return "已暂停";
    case "needs_reauth":
      return "需重新验证";
    case "running":
      return "执行中";
    case "idle":
    default:
      return "已启用";
  }
}

function accountStatusPill(hosting: HostingAccount | null): string {
  if (!hosting) return "md3-pill-muted";
  switch (hosting.status) {
    case "paused":
      return "md3-pill-muted";
    case "needs_reauth":
      return "md3-pill-error";
    case "running":
      return "md3-pill-secondary";
    case "idle":
    default:
      return "md3-pill-primary";
  }
}

function runStatusLabel(status: string): string {
  switch (status) {
    case "running":
      return "执行中";
    case "completed":
      return "已完成";
    case "failed":
      return "失败";
    case "needs_reauth":
      return "需重新验证";
    case "cancelled":
      return "已取消";
    default:
      return status || "未知";
  }
}

function runStatusPill(status: string): string {
  switch (status) {
    case "completed":
      return "md3-pill-primary";
    case "failed":
    case "needs_reauth":
      return "md3-pill-error";
    case "running":
      return "md3-pill-secondary";
    default:
      return "md3-pill-muted";
  }
}

function clampScore(raw: string): number {
  return Math.round(Math.max(0, Math.min(100, Number(raw) || 0)));
}

export function HostingPanel({
  sessionToken,
  onSessionExpired,
  onRelogin,
}: HostingPanelProps) {
  const [hosting, setHosting] = useState<HostingAccount | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [scoreMin, setScoreMin] = useState(DEFAULT_SCORE_MIN);
  const [scoreMax, setScoreMax] = useState(DEFAULT_SCORE_MAX);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const inFlightRef = useRef(false);
  const requestIdRef = useRef(0);
  const onSessionExpiredRef = useRef(onSessionExpired);
  onSessionExpiredRef.current = onSessionExpired;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const applyHosting = useCallback((next: HostingAccount | null) => {
    setHosting(next);
    if (next) {
      setEnabled(next.enabled);
      setScoreMin(next.score_min);
      setScoreMax(next.score_max);
    } else {
      setEnabled(false);
      setScoreMin(DEFAULT_SCORE_MIN);
      setScoreMax(DEFAULT_SCORE_MAX);
    }
  }, []);

  const loadHosting = useCallback(
    async (options: { initial?: boolean; silent?: boolean } = {}) => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;
      const requestId = requestIdRef.current + 1;
      requestIdRef.current = requestId;
      if (options.initial) {
        setLoading(true);
        setError(null);
        setNotice(null);
      }
      try {
        const res = await getHosting(sessionToken);
        if (!mountedRef.current || requestId !== requestIdRef.current) return;
        applyHosting(res.hosting);
        setLoaded(true);
        if (!options.silent) setError(null);
      } catch (err) {
        if (!mountedRef.current || requestId !== requestIdRef.current) return;
        if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
          onSessionExpiredRef.current(formatApiError(err));
          return;
        }
        if (!options.silent) setError(formatApiError(err));
      } finally {
        if (requestId === requestIdRef.current) {
          inFlightRef.current = false;
          if (mountedRef.current && options.initial) setLoading(false);
        }
      }
    },
    [sessionToken, applyHosting]
  );

  useEffect(() => {
    requestIdRef.current += 1;
    inFlightRef.current = false;
    setLoaded(false);
    void loadHosting({ initial: true });
  }, [sessionToken, loadHosting]);

  // Light polling while a hosted round is running.
  useEffect(() => {
    if (!loaded || hosting?.status !== "running") return;
    const timer = window.setInterval(() => {
      void loadHosting({ silent: true });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [loaded, hosting?.status, loadHosting]);

  const handleRequestError = (err: unknown) => {
    if (err instanceof ApiError && err.code === "SESSION_EXPIRED") {
      onSessionExpiredRef.current(formatApiError(err));
      return;
    }
    setError(formatApiError(err));
  };

  const validateScores = (): string | null => {
    if (
      !Number.isInteger(scoreMin) ||
      !Number.isInteger(scoreMax) ||
      scoreMin < 0 ||
      scoreMin > 100 ||
      scoreMax < 0 ||
      scoreMax > 100
    ) {
      return "分数范围必须为 0 到 100 之间的整数";
    }
    if (scoreMin > scoreMax) {
      return "最低分不能高于最高分";
    }
    return null;
  };

  const submitUpdate = async (nextEnabled: boolean, successNotice: string) => {
    if (!loaded) return;
    const validationError = validateScores();
    if (validationError) {
      setError(validationError);
      setNotice(null);
      return;
    }
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const res = await updateHosting(sessionToken, {
        enabled: nextEnabled,
        score_min: scoreMin,
        score_max: scoreMax,
      });
      applyHosting(res.hosting);
      setNotice(successNotice);
    } catch (err) {
      handleRequestError(err);
    } finally {
      setSaving(false);
    }
  };

  const handleSave = () => submitUpdate(enabled, "托管设置已保存");

  const handleToggle = () => {
    const nextEnabled = !(hosting?.enabled ?? false);
    return submitUpdate(
      nextEnabled,
      nextEnabled ? "账号托管已开启" : "账号托管已暂停"
    );
  };

  const handleRunNow = async () => {
    if (!loaded) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const res = await runHostingNow(sessionToken);
      applyHosting(res.hosting);
      setNotice("已请求立即执行，执行进度将在稍后更新");
      window.setTimeout(() => {
        void loadHosting({ silent: true });
      }, 1200);
    } catch (err) {
      handleRequestError(err);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!loaded) return;
    const confirmed = window.confirm(
      "确定要取消当前账号的托管吗？托管配置与执行历史将被删除。"
    );
    if (!confirmed) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      await deleteHosting(sessionToken);
      applyHosting(null);
      setNotice("已取消账号托管");
    } catch (err) {
      handleRequestError(err);
    } finally {
      setSaving(false);
    }
  };

  const running = hosting?.status === "running";
  const busy = saving || running || !loaded;
  const needsReauth = hosting?.status === "needs_reauth";

  return (
    <mdui-card variant="elevated" className="w-full p-4 sm:p-6 space-y-5 block">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2">
          <mdui-icon-verified-user
            style={{
              fontSize: "1.125rem",
              color: "rgb(var(--mdui-color-primary))",
            }}
          />
          <h2 className="font-semibold text-sm tracking-tight m-0">账号托管</h2>
        </div>
        <div className="flex items-center gap-2">
          <mdui-button-icon
            variant="outlined"
            aria-label="刷新托管状态"
            disabled={loading || undefined}
            onClick={() => void loadHosting({ initial: !loaded })}
          >
            <mdui-icon-refresh />
          </mdui-button-icon>
          <span className={`md3-pill ${accountStatusPill(hosting)}`}>
            {accountStatusLabel(hosting)}
          </span>
        </div>
      </div>

      {loading ? (
        <p
          className="text-sm m-0"
          style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
        >
          正在加载托管状态...
        </p>
      ) : (
        <>
          {error && (
            <div role="alert" className="md3-alert-error flex-wrap">
              <mdui-icon-error-outline
                style={{ fontSize: "1.125rem", flexShrink: 0 }}
              />
              <span className="flex-1 min-w-[12rem]">{error}</span>
              {!loaded && (
                <mdui-button
                  variant="tonal"
                  onClick={() => void loadHosting({ initial: true })}
                >
                  <mdui-icon-refresh slot="icon" />
                  重新加载
                </mdui-button>
              )}
            </div>
          )}

          {notice && (
            <div role="status" className="md3-banner-info">
              <mdui-icon-info
                style={{ fontSize: "1.05rem", flexShrink: 0 }}
              />
              <span>{notice}</span>
            </div>
          )}

          {needsReauth && (
            <div role="alert" className="md3-alert-error flex-wrap">
              <mdui-icon-error-outline
                style={{ fontSize: "1.125rem", flexShrink: 0 }}
              />
              <span className="flex-1 min-w-[12rem]">
                登录凭证已失效，托管已暂停等待重新验证。
                如果当前登录会话仍然有效，直接点击「保存设置」即可刷新凭证；否则请重新登录后恢复托管。
              </span>
              <mdui-button variant="filled" onClick={onRelogin}>
                <mdui-icon-login slot="icon" />
                重新登录并恢复托管
              </mdui-button>
            </div>
          )}

          <div className="md3-banner-info">
            <mdui-icon-info
              style={{ fontSize: "1.05rem", flexShrink: 0, marginTop: "0.1rem" }}
            />
            <div className="space-y-0.5">
              <div>
                {hosting
                  ? `执行计划：${hosting.schedule}（${hosting.timezone}）`
                  : "执行计划：开启托管后由服务端计划决定"}
              </div>
              {hosting && (
                <div>下次执行：{formatTime(hosting.next_run_at)}</div>
              )}
            </div>
          </div>

          <div className="space-y-2.5">
            <span
              className="block text-xs font-medium"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              每次提交分数范围 (0 - 100)
            </span>
            <div className="grid grid-cols-2 gap-2.5">
              <MduiTextField
                type="number"
                label="最低分"
                min={0}
                max={100}
                disabled={busy}
                value={String(scoreMin)}
                className="w-full block"
                onInputValue={(v) => setScoreMin(clampScore(v))}
              />
              <MduiTextField
                type="number"
                label="最高分"
                min={0}
                max={100}
                disabled={busy}
                value={String(scoreMax)}
                className="w-full block"
                onInputValue={(v) => setScoreMax(clampScore(v))}
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <mdui-button
              variant="filled"
              loading={saving || undefined}
              disabled={busy || undefined}
              onClick={() => void handleSave()}
            >
              <mdui-icon-done-all slot="icon" />
              保存设置
            </mdui-button>

            <mdui-button
              variant="tonal"
              disabled={busy || undefined}
              onClick={() => void handleToggle()}
            >
              {hosting?.enabled ? (
                <mdui-icon-stop slot="icon" />
              ) : (
                <mdui-icon-play-arrow slot="icon" />
              )}
              {hosting?.enabled ? "暂停托管" : "开启托管"}
            </mdui-button>

            <mdui-button
              variant="outlined"
              disabled={
                busy ||
                !hosting ||
                !hosting.enabled ||
                hosting.reauth_required ||
                undefined
              }
              onClick={() => void handleRunNow()}
            >
              <mdui-icon-refresh slot="icon" />
              立即执行
            </mdui-button>

            <mdui-button
              variant="outlined"
              disabled={saving || !loaded || !hosting || undefined}
              onClick={() => void handleDelete()}
              style={
                {
                  "--mdui-color-primary": "var(--mdui-color-error)",
                  "--mdui-color-on-primary": "var(--mdui-color-on-error)",
                } as Record<string, string>
              }
            >
              <mdui-icon-logout slot="icon" />
              取消托管
            </mdui-button>
          </div>

          <div className="space-y-2">
            <h3
              className="text-xs font-semibold tracking-tight m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              最近一次执行
            </h3>
            {hosting?.last_run_at ? (
              <div className="space-y-1.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span>时间：{formatTime(hosting.last_run_at)}</span>
                  <span
                    className={`md3-pill ${runStatusPill(hosting.last_run_status)}`}
                  >
                    {runStatusLabel(hosting.last_run_status)}
                  </span>
                </div>
                {hosting.last_run_counts && (
                  <div className="flex flex-wrap gap-2">
                    <span className="md3-pill md3-pill-muted">
                      总计 {hosting.last_run_counts.total}
                    </span>
                    <span className="md3-pill md3-pill-primary">
                      成功 {hosting.last_run_counts.succeeded}
                    </span>
                    <span className="md3-pill md3-pill-error">
                      失败 {hosting.last_run_counts.failed}
                    </span>
                    <span className="md3-pill md3-pill-muted">
                      跳过 {hosting.last_run_counts.skipped}
                    </span>
                  </div>
                )}
                {hosting.last_run_message && (
                  <p
                    className="m-0"
                    style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
                  >
                    {hosting.last_run_message}
                  </p>
                )}
              </div>
            ) : (
              <p
                className="text-xs m-0"
                style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
              >
                暂无执行记录
              </p>
            )}
          </div>

          <div className="space-y-2">
            <h3
              className="text-xs font-semibold tracking-tight m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              执行历史
            </h3>
            {!hosting || hosting.runs.length === 0 ? (
              <p
                className="text-xs m-0"
                style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
              >
                暂无执行记录
              </p>
            ) : (
              <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                {hosting.runs.map((run) => (
                  <div
                    key={run.id}
                    className="rounded-lg p-2.5 text-xs space-y-1.5"
                    style={{
                      backgroundColor:
                        "rgb(var(--mdui-color-surface-container-high))",
                    }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono">
                        {formatTime(run.started_at)}
                      </span>
                      <span className={`md3-pill ${runStatusPill(run.status)}`}>
                        {runStatusLabel(run.status)}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <span className="md3-pill md3-pill-muted">
                        总计 {run.total}
                      </span>
                      <span className="md3-pill md3-pill-primary">
                        成功 {run.succeeded}
                      </span>
                      <span className="md3-pill md3-pill-error">
                        失败 {run.failed}
                      </span>
                      <span className="md3-pill md3-pill-muted">
                        跳过 {run.skipped}
                      </span>
                    </div>
                    {run.finished_at && (
                      <div
                        style={{
                          color: "rgb(var(--mdui-color-on-surface-variant))",
                        }}
                      >
                        结束：{formatTime(run.finished_at)}
                      </div>
                    )}
                    {run.message && <div>{run.message}</div>}
                  </div>
                ))}
              </div>
            )}
          </div>

          <ul
            className="text-xs leading-relaxed m-0 pl-4 space-y-1 list-disc"
            style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
          >
            <li>只补未完成作业，已完成或已有分数的单元不会重复提交。</li>
            <li>自动覆盖所有等级与分区，无需手动勾选。</li>
            <li>不保存账号密码，仅保存加密后的登录会话凭证。</li>
            <li>登录失效时自动暂停并等待重新验证。</li>
            <li>重新登录后自动恢复托管。</li>
          </ul>
        </>
      )}
    </mdui-card>
  );
}
