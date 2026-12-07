import { CheckSquare, Info, Search, Square } from "lucide-react";

export interface LessonFilterState {
  section: string;
  query: string;
  onlyIncomplete: boolean;
  lowScoreEnabled: boolean;
  lowScoreBelow: number;
  teachersPick: boolean;
  studentsPick: boolean;
  hideLocked: boolean;
}

interface LessonFiltersProps {
  filters: LessonFilterState;
  sectionCounts: Record<string, number>;
  filteredSelectableCount: number;
  selectedCount: number;
  disabled: boolean;
  onChange: (next: LessonFilterState) => void;
  onSelectAllFiltered: () => void;
  onSelectAllIncomplete: () => void;
  onClearSelection: () => void;
}

const SECTION_LABELS: Record<string, string> = {
  main: "主课程列表",
  extended_speaking: "Extended Speaking",
  extended_writing: "Extended Writing",
};

export function LessonFilters({
  filters,
  sectionCounts,
  filteredSelectableCount,
  selectedCount,
  disabled,
  onChange,
  onSelectAllFiltered,
  onSelectAllIncomplete,
  onClearSelection,
}: LessonFiltersProps) {
  const sections = Object.keys(sectionCounts);

  return (
    <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {sections.map((sec) => {
            const active = filters.section === sec;
            return (
              <button
                key={sec}
                type="button"
                onClick={() => onChange({ ...filters, section: sec })}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                  active
                    ? "bg-indigo-600 text-white"
                    : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"
                }`}
              >
                {SECTION_LABELS[sec] || sec} ({sectionCounts[sec]})
              </button>
            );
          })}
        </div>

        <div className="relative flex-1 min-w-[200px] max-w-xs">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={filters.query}
            onChange={(e) => onChange({ ...filters, query: e.target.value })}
            placeholder="搜索主题 / 模块 / 单元名称..."
            className="w-full pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
      </div>

      {filters.section !== "main" && (
        <div className="flex items-center gap-2 rounded-xl bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-900/50 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          <Info className="w-4 h-4 shrink-0" />
          <span>
            该分区为 Extended Speaking / Writing 拓展任务，可能并非标准客观题自动计分单元，请按需勾选。
          </span>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={filters.onlyIncomplete}
              onChange={(e) => onChange({ ...filters, onlyIncomplete: e.target.checked })}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>仅看未完成 / New</span>
          </label>

          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={filters.lowScoreEnabled}
              onChange={(e) => onChange({ ...filters, lowScoreEnabled: e.target.checked })}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>分数低于</span>
            <input
              type="number"
              min={0}
              max={100}
              value={filters.lowScoreBelow}
              onChange={(e) =>
                onChange({
                  ...filters,
                  lowScoreBelow: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                })
              }
              className="w-14 px-1.5 py-0.5 rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-center"
            />
          </label>

          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={filters.teachersPick}
              onChange={(e) => onChange({ ...filters, teachersPick: e.target.checked })}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>Teacher’s Pick</span>
          </label>

          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={filters.studentsPick}
              onChange={(e) => onChange({ ...filters, studentsPick: e.target.checked })}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>Student’s Pick</span>
          </label>

          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={filters.hideLocked}
              onChange={(e) => onChange({ ...filters, hideLocked: e.target.checked })}
              className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>隐藏已锁定</span>
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={disabled || filteredSelectableCount === 0}
            onClick={onSelectAllFiltered}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <CheckSquare className="w-3.5 h-3.5 text-indigo-500" />
            全选当前筛选 ({filteredSelectableCount})
          </button>

          <button
            type="button"
            disabled={disabled}
            onClick={onSelectAllIncomplete}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            勾选未完成
          </button>

          <button
            type="button"
            disabled={disabled || selectedCount === 0}
            onClick={onClearSelection}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Square className="w-3.5 h-3.5 text-slate-400" />
            清空 ({selectedCount})
          </button>
        </div>
      </div>
    </div>
  );
}
