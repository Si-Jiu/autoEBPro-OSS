import { MduiTabs, MduiTextField } from "./MduiControls";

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
    <mdui-card variant="outlined" className="w-full p-4 space-y-3.5 block">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <MduiTabs
            value={filters.section}
            variant="secondary"
            onChangeValue={(sec) => onChange({ ...filters, section: sec })}
          >
            {sections.map((sec) => (
              <mdui-tab key={sec} value={sec}>
                {SECTION_LABELS[sec] || sec} ({sectionCounts[sec]})
              </mdui-tab>
            ))}
          </MduiTabs>
        </div>

        <div className="w-full sm:w-64">
          <MduiTextField
            value={filters.query}
            placeholder="搜索主题 / 模块 / 单元..."
            variant="outlined"
            clearable
            className="w-full block md3-select-compact"
            onInputValue={(q) => onChange({ ...filters, query: q })}
          >
            <mdui-icon-search slot="icon" />
          </MduiTextField>
        </div>
      </div>

      {filters.section !== "main" && (
        <div className="md3-banner-info">
          <mdui-icon-info style={{ fontSize: "1rem", flexShrink: 0 }} />
          <span>
            该分区为 Extended Speaking / Writing 拓展任务，可能并非标准客观题自动计分单元，请按需勾选。
          </span>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <mdui-chip
          variant="filter"
          selected={filters.onlyIncomplete || undefined}
          onClick={() => onChange({ ...filters, onlyIncomplete: !filters.onlyIncomplete })}
        >
          仅看未完成 / New
        </mdui-chip>

        <mdui-chip
          variant="filter"
          selected={filters.lowScoreEnabled || undefined}
          onClick={() => onChange({ ...filters, lowScoreEnabled: !filters.lowScoreEnabled })}
        >
          分数低于 {filters.lowScoreBelow}
        </mdui-chip>

        {filters.lowScoreEnabled && (
          <MduiTextField
            type="number"
            min={0}
            max={100}
            value={String(filters.lowScoreBelow)}
            variant="outlined"
            label="阈值"
            className="md3-compact-number md3-select-compact"
            onInputValue={(v) =>
              onChange({
                ...filters,
                lowScoreBelow: Math.max(0, Math.min(100, Number(v) || 0)),
              })
            }
          />
        )}

        <mdui-chip
          variant="filter"
          selected={filters.teachersPick || undefined}
          onClick={() => onChange({ ...filters, teachersPick: !filters.teachersPick })}
        >
          Teacher’s Pick
        </mdui-chip>

        <mdui-chip
          variant="filter"
          selected={filters.studentsPick || undefined}
          onClick={() => onChange({ ...filters, studentsPick: !filters.studentsPick })}
        >
          Student’s Pick
        </mdui-chip>

        <mdui-chip
          variant="filter"
          selected={filters.hideLocked || undefined}
          onClick={() => onChange({ ...filters, hideLocked: !filters.hideLocked })}
        >
          隐藏已锁定
        </mdui-chip>
      </div>

      <mdui-divider className="block" />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <span
          className="text-xs"
          style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
        >
          当前可勾选 {filteredSelectableCount} 项，已勾选 {selectedCount} 项
        </span>

        <div className="flex flex-wrap items-center gap-2">
          <mdui-button
            variant="tonal"
            disabled={disabled || filteredSelectableCount === 0 || undefined}
            onClick={onSelectAllFiltered}
          >
            <mdui-icon-done-all slot="icon" />
            全选当前筛选 ({filteredSelectableCount})
          </mdui-button>

          <mdui-button
            variant="outlined"
            disabled={disabled || undefined}
            onClick={onSelectAllIncomplete}
          >
            <mdui-icon-checklist slot="icon" />
            勾选未完成
          </mdui-button>

          <mdui-button
            variant="text"
            disabled={disabled || selectedCount === 0 || undefined}
            onClick={onClearSelection}
          >
            <mdui-icon-check-box-outline-blank slot="icon" />
            清空 ({selectedCount})
          </mdui-button>
        </div>
      </div>
    </mdui-card>
  );
}
