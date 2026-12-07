import type { LessonItem, TaskItemState } from "../types";
import { MduiCheckbox } from "./MduiControls";

interface LessonTableProps {
  lessons: LessonItem[];
  selectedIds: Set<string>;
  taskItemsById: Record<string, TaskItemState>;
  disabled: boolean;
  onToggleOne: (lessonId: string) => void;
}

function StatusBadge({ status, detail }: { status: string; detail: string }) {
  const s = status.toLowerCase();
  if (s === "completed") {
    return (
      <span title={detail} className="md3-pill md3-pill-primary">
        Completed
      </span>
    );
  }
  if (s === "incomplete") {
    return (
      <span title={detail} className="md3-pill md3-pill-tertiary">
        Incomplete
      </span>
    );
  }
  if (s === "new") {
    return (
      <span title={detail} className="md3-pill md3-pill-secondary">
        New
      </span>
    );
  }
  if (s === "locked") {
    return (
      <span title={detail || "Locked"} className="md3-pill md3-pill-muted">
        <mdui-icon-lock style={{ fontSize: "0.75rem" }} />
        Locked
      </span>
    );
  }
  return <span className="md3-pill md3-pill-muted">{status || "-"}</span>;
}

function TaskStatusPill({ item }: { item: TaskItemState }) {
  switch (item.status) {
    case "pending":
      return <span className="md3-pill md3-pill-muted">排队中</span>;
    case "waiting":
      return <span className="md3-pill md3-pill-tertiary">等待延时</span>;
    case "running":
      return (
        <span className="md3-pill md3-pill-secondary animate-pulse">提交中...</span>
      );
    case "succeeded":
      return (
        <span className="md3-pill md3-pill-primary">
          已提交 ({item.submitted_score ?? "-"}分)
        </span>
      );
    case "failed":
      return (
        <span title={item.error_message || ""} className="md3-pill md3-pill-error">
          失败 ({item.error_code || "ERR"})
        </span>
      );
    case "skipped":
      return <span className="md3-pill md3-pill-muted">已跳过</span>;
  }
}

export function LessonTable({
  lessons,
  selectedIds,
  taskItemsById,
  disabled,
  onToggleOne,
}: LessonTableProps) {
  if (lessons.length === 0) {
    return (
      <mdui-card variant="outlined" className="w-full py-14 text-center block">
        <span
          className="text-sm"
          style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
        >
          当前筛选条件下没有匹配的课程单元
        </span>
      </mdui-card>
    );
  }

  return (
    <mdui-card variant="outlined" className="w-full overflow-hidden block">
      <div className="md3-table-wrap">
        <table className="md3-lesson-table">
          <thead>
            <tr>
              <th className="w-12 text-center">选</th>
              <th>类别</th>
              <th>单元信息</th>
              <th className="text-center">状态</th>
              <th className="text-center">分数</th>
              <th className="hidden md:table-cell">发布 / 截止</th>
              <th className="text-right">任务状态</th>
            </tr>
          </thead>
          <tbody>
            {lessons.map((lesson, idx) => {
              const id = lesson.lesson_id;
              const checked = Boolean(id && selectedIds.has(id));
              const taskItem = id ? taskItemsById[id] : undefined;
              const rowDisabled = disabled || !lesson.selectable || !id;

              return (
                <tr
                  key={id || `${lesson.title}-${idx}`}
                  onClick={() => {
                    if (!rowDisabled && id) onToggleOne(id);
                  }}
                  className={[
                    rowDisabled ? "is-disabled" : "is-selectable",
                    checked ? "is-selected" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                >
                  <td
                    className="text-center"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <MduiCheckbox
                      checked={checked}
                      disabled={rowDisabled}
                      title={
                        !lesson.selectable
                          ? lesson.status_detail || "已锁定不可提交"
                          : undefined
                      }
                      onToggle={() => id && onToggleOne(id)}
                    />
                  </td>

                  <td className="whitespace-nowrap">
                    {lesson.category === "teachers_pick" ? (
                      <span className="md3-pill md3-pill-secondary">Teacher</span>
                    ) : lesson.category === "students_pick" ? (
                      <span className="md3-pill md3-pill-primary">Student</span>
                    ) : (
                      <span
                        className="text-xs"
                        style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
                      >
                        -
                      </span>
                    )}
                  </td>

                  <td className="min-w-[220px]">
                    {(lesson.theme || lesson.module) && (
                      <div
                        className="text-[11px] truncate max-w-md"
                        style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
                      >
                        {[lesson.theme, lesson.module].filter(Boolean).join(" / ")}
                      </div>
                    )}
                    <div className="font-medium text-sm">{lesson.title}</div>
                  </td>

                  <td className="text-center whitespace-nowrap">
                    <StatusBadge
                      status={lesson.status}
                      detail={lesson.status_detail}
                    />
                  </td>

                  <td className="text-center font-mono text-xs font-semibold">
                    {lesson.score_text || "-"}
                  </td>

                  <td
                    className="hidden md:table-cell text-[11px] whitespace-nowrap"
                    style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
                  >
                    {lesson.release_date || "-"}
                    {lesson.expiry_date ? ` → ${lesson.expiry_date}` : ""}
                  </td>

                  <td className="text-right whitespace-nowrap">
                    {taskItem ? (
                      <TaskStatusPill item={taskItem} />
                    ) : (
                      <span
                        className="text-[11px]"
                        style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
                      >
                        -
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </mdui-card>
  );
}
