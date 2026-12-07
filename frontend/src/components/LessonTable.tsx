import { Lock } from "lucide-react";
import type { LessonItem, TaskItemState } from "../types";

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
      <span
        title={detail}
        className="inline-flex items-center rounded-full bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 px-2 py-0.5 text-[11px] font-semibold"
      >
        Completed
      </span>
    );
  }
  if (s === "incomplete") {
    return (
      <span
        title={detail}
        className="inline-flex items-center rounded-full bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 px-2 py-0.5 text-[11px] font-semibold"
      >
        Incomplete
      </span>
    );
  }
  if (s === "new") {
    return (
      <span
        title={detail}
        className="inline-flex items-center rounded-full bg-sky-100 dark:bg-sky-950/60 text-sky-700 dark:text-sky-300 px-2 py-0.5 text-[11px] font-semibold"
      >
        New
      </span>
    );
  }
  if (s === "locked") {
    return (
      <span
        title={detail || "Locked"}
        className="inline-flex items-center gap-1 rounded-full bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-400 px-2 py-0.5 text-[11px] font-medium"
      >
        <Lock className="w-3 h-3" />
        Locked
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 px-2 py-0.5 text-[11px]">
      {status || "-"}
    </span>
  );
}

function TaskStatusPill({ item }: { item: TaskItemState }) {
  switch (item.status) {
    case "pending":
      return <span className="text-[11px] text-slate-400">排队中</span>;
    case "waiting":
      return <span className="text-[11px] text-amber-500 font-medium">等待延时</span>;
    case "running":
      return <span className="text-[11px] text-indigo-500 font-semibold animate-pulse">提交中...</span>;
    case "succeeded":
      return (
        <span className="text-[11px] text-emerald-600 dark:text-emerald-400 font-semibold">
          已提交 ({item.submitted_score ?? "-"}分)
        </span>
      );
    case "failed":
      return (
        <span
          title={item.error_message || ""}
          className="text-[11px] text-rose-600 dark:text-rose-400 font-semibold"
        >
          失败 ({item.error_code || "ERR"})
        </span>
      );
    case "skipped":
      return <span className="text-[11px] text-slate-400">已跳过</span>;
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
      <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 py-14 text-center text-sm text-slate-500 dark:text-slate-400">
        当前筛选条件下没有匹配的课程单元
      </div>
    );
  }

  return (
    <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
      <div className="overflow-x-auto max-h-[620px] overflow-y-auto">
        <table className="w-full text-left border-collapse text-xs sm:text-sm">
          <thead className="sticky top-0 z-10 bg-slate-50 dark:bg-slate-800/95 border-b border-slate-200 dark:border-slate-800 text-[11px] uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <tr>
              <th className="py-3 px-3 w-10 text-center">选</th>
              <th className="py-3 px-3">类别</th>
              <th className="py-3 px-3">单元信息</th>
              <th className="py-3 px-3 text-center">状态</th>
              <th className="py-3 px-3 text-center">分数</th>
              <th className="py-3 px-3 hidden md:table-cell">发布 / 截止</th>
              <th className="py-3 px-3 text-right">任务状态</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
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
                  className={`transition-colors ${
                    rowDisabled
                      ? "opacity-60 cursor-not-allowed"
                      : "hover:bg-slate-50 dark:hover:bg-slate-800/50 cursor-pointer"
                  } ${checked ? "bg-indigo-50/60 dark:bg-indigo-950/25" : ""}`}
                >
                  <td className="py-2.5 px-3 text-center" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={rowDisabled}
                      title={!lesson.selectable ? lesson.status_detail || "已锁定不可提交" : ""}
                      onChange={() => id && onToggleOne(id)}
                      className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 cursor-pointer disabled:cursor-not-allowed"
                    />
                  </td>

                  <td className="py-2.5 px-3 whitespace-nowrap">
                    {lesson.category === "teachers_pick" ? (
                      <span className="inline-flex rounded-md bg-purple-100 dark:bg-purple-950/50 text-purple-700 dark:text-purple-300 px-2 py-0.5 text-[11px] font-medium">
                        Teacher
                      </span>
                    ) : lesson.category === "students_pick" ? (
                      <span className="inline-flex rounded-md bg-blue-100 dark:bg-blue-950/50 text-blue-700 dark:text-blue-300 px-2 py-0.5 text-[11px] font-medium">
                        Student
                      </span>
                    ) : (
                      <span className="text-slate-400 text-[11px]">-</span>
                    )}
                  </td>

                  <td className="py-2.5 px-3 min-w-[220px]">
                    {(lesson.theme || lesson.module) && (
                      <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate max-w-md">
                        {[lesson.theme, lesson.module].filter(Boolean).join(" / ")}
                      </div>
                    )}
                    <div className="font-medium text-slate-900 dark:text-slate-100">
                      {lesson.title}
                    </div>
                  </td>

                  <td className="py-2.5 px-3 text-center whitespace-nowrap">
                    <StatusBadge status={lesson.status} detail={lesson.status_detail} />
                  </td>

                  <td className="py-2.5 px-3 text-center font-mono text-xs font-semibold">
                    {lesson.score_text || "-"}
                  </td>

                  <td className="py-2.5 px-3 hidden md:table-cell text-[11px] text-slate-500 dark:text-slate-400 whitespace-nowrap">
                    {lesson.release_date || "-"}
                    {lesson.expiry_date ? ` → ${lesson.expiry_date}` : ""}
                  </td>

                  <td className="py-2.5 px-3 text-right whitespace-nowrap">
                    {taskItem ? <TaskStatusPill item={taskItem} /> : <span className="text-[11px] text-slate-400">-</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
