import { LogOut, Moon, RefreshCw, Sun, User as UserIcon } from "lucide-react";
import type { LevelInfo, ProgrammeInfo, UserInfo } from "../types";

interface HeaderBarProps {
  user: UserInfo;
  programmes: ProgrammeInfo[];
  activeProgrammeId: string | null;
  levels: LevelInfo[];
  activeLevelId: string | null;
  loadingLessons: boolean;
  taskRunning: boolean;
  dark: boolean;
  onToggleTheme: () => void;
  onProgrammeChange: (programmeId: string) => void;
  onLevelChange: (levelId: string) => void;
  onRefresh: () => void;
  onLogout: () => void;
}

export function HeaderBar({
  user,
  programmes,
  activeProgrammeId,
  levels,
  activeLevelId,
  loadingLessons,
  taskRunning,
  dark,
  onToggleTheme,
  onProgrammeChange,
  onLevelChange,
  onRefresh,
  onLogout,
}: HeaderBarProps) {
  return (
    <header className="sticky top-0 z-20 border-b border-slate-200 dark:border-slate-800 bg-white/90 dark:bg-slate-900/90 backdrop-blur">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-xl bg-indigo-600 text-white font-extrabold text-sm flex items-center justify-center">
            EB
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="font-bold text-base tracking-tight">Wiseman Auto Score</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 dark:bg-slate-800 px-2.5 py-0.5 text-xs font-medium text-slate-600 dark:text-slate-300">
                <UserIcon className="w-3 h-3" />
                {user.name || user.username}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {user.username}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {programmes.length > 1 && (
            <select
              value={activeProgrammeId || ""}
              onChange={(e) => onProgrammeChange(e.target.value)}
              disabled={loadingLessons || taskRunning}
              className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-2.5 py-1.5 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50"
              aria-label="选择课程"
            >
              {programmes.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}

          {levels.length > 0 && (
            <select
              value={activeLevelId || ""}
              onChange={(e) => onLevelChange(e.target.value)}
              disabled={loadingLessons || taskRunning}
              className="rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-2.5 py-1.5 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-50"
              aria-label="切换级别"
            >
              {levels.map((lvl) => (
                <option key={lvl.id} value={lvl.id}>
                  {lvl.name}
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={onRefresh}
            disabled={loadingLessons || taskRunning}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingLessons ? "animate-spin" : ""}`} />
            刷新列表
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            className="p-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-50 dark:hover:bg-slate-700 transition-colors cursor-pointer"
            aria-label="切换主题"
          >
            {dark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>

          <button
            type="button"
            onClick={onLogout}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 dark:border-rose-900/60 bg-rose-50 dark:bg-rose-950/40 hover:bg-rose-100 dark:hover:bg-rose-900/40 text-rose-700 dark:text-rose-300 px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            退出
          </button>
        </div>
      </div>
    </header>
  );
}
