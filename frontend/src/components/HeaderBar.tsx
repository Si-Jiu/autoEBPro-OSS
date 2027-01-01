import type { LevelInfo, ProgrammeInfo, UserInfo } from "../types";
import { MduiSegmentedGroup, MduiSelect } from "./MduiControls";

interface HeaderBarProps {
  user: UserInfo;
  programmes: ProgrammeInfo[];
  activeProgrammeId: string | null;
  levels: LevelInfo[];
  activeLevelId: string | null;
  loadingLessons: boolean;
  taskRunning: boolean;
  view: "score" | "hosting";
  dark: boolean;
  hostingNeedsReauth: boolean;
  onViewChange: (view: "score" | "hosting") => void;
  onToggleTheme: () => void;
  onProgrammeChange: (programmeId: string) => void;
  onLevelChange: (levelId: string) => void;
  onRefresh: () => void;
  onLogout: () => void;
  onRelogin: () => void;
}

export function HeaderBar({
  user,
  programmes,
  activeProgrammeId,
  levels,
  activeLevelId,
  loadingLessons,
  taskRunning,
  view,
  dark,
  hostingNeedsReauth,
  onViewChange,
  onToggleTheme,
  onProgrammeChange,
  onLevelChange,
  onRefresh,
  onLogout,
  onRelogin,
}: HeaderBarProps) {
  return (
    <header className="md3-app-bar">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 py-2.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className="w-10 h-10 rounded-xl flex items-center justify-center font-bold text-sm"
            style={{
              backgroundColor: "rgb(var(--mdui-color-primary-container))",
              color: "rgb(var(--mdui-color-on-primary-container))",
            }}
          >
            EB
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-semibold text-base tracking-tight">
                Wiseman Auto Score
              </span>
              <span className="md3-pill md3-pill-secondary">
                <mdui-icon-person style={{ fontSize: "0.875rem" }} />
                {user.name || user.username}
              </span>
            </div>
            <p
              className="text-xs m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              {user.username}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {hostingNeedsReauth && (
            <div role="alert" className="flex flex-wrap items-center gap-2">
              <span className="md3-pill md3-pill-error">
                <mdui-icon-error-outline style={{ fontSize: "0.875rem" }} />
                托管登录已失效
              </span>
              <mdui-button variant="filled" onClick={onRelogin}>
                <mdui-icon-login slot="icon" />
                重新登录并恢复托管
              </mdui-button>
            </div>
          )}

          <MduiSegmentedGroup
            value={view}
            onChangeValue={(next) =>
              onViewChange(next === "hosting" ? "hosting" : "score")
            }
          >
            <mdui-segmented-button value="score">手动刷分</mdui-segmented-button>
            <mdui-segmented-button value="hosting">账号托管</mdui-segmented-button>
          </MduiSegmentedGroup>

          {programmes.length > 1 && (
            <MduiSelect
              ariaLabel="选择课程"
              value={activeProgrammeId || ""}
              variant="outlined"
              disabled={loadingLessons || taskRunning}
              className="md3-select-compact w-44"
              onChangeValue={onProgrammeChange}
            >
              {programmes.map((p) => (
                <mdui-menu-item key={p.id} value={p.id}>
                  {p.name}
                </mdui-menu-item>
              ))}
            </MduiSelect>
          )}

          {levels.length > 0 && (
            <MduiSelect
              ariaLabel="切换级别"
              value={activeLevelId || ""}
              variant="outlined"
              disabled={loadingLessons || taskRunning}
              className="md3-select-compact w-36"
              onChangeValue={onLevelChange}
            >
              {levels.map((lvl) => (
                <mdui-menu-item key={lvl.id} value={lvl.id}>
                  {lvl.name}
                </mdui-menu-item>
              ))}
            </MduiSelect>
          )}

          <mdui-button
            variant="tonal"
            loading={loadingLessons || undefined}
            disabled={loadingLessons || taskRunning || undefined}
            onClick={onRefresh}
          >
            <mdui-icon-refresh slot="icon" />
            刷新列表
          </mdui-button>

          <mdui-tooltip content={dark ? "切换至浅色主题" : "切换至深色主题"}>
            <mdui-button-icon
              variant="outlined"
              onClick={onToggleTheme}
              aria-label="切换主题"
            >
              {dark ? <mdui-icon-light-mode /> : <mdui-icon-dark-mode />}
            </mdui-button-icon>
          </mdui-tooltip>

          <mdui-button variant="outlined" onClick={onLogout}>
            <mdui-icon-logout slot="icon" />
            退出
          </mdui-button>
        </div>
      </div>
    </header>
  );
}
