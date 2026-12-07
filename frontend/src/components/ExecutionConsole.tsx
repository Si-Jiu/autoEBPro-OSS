import { useEffect, useRef } from "react";
import { Terminal } from "lucide-react";
import type { TaskEvent, TaskSummaryResponse } from "../types";

interface ExecutionConsoleProps {
  task: TaskSummaryResponse | null;
  events: TaskEvent[];
}

function eventColor(type: string): string {
  switch (type) {
    case "item_succeeded":
    case "task_finished":
      return "text-emerald-400";
    case "item_failed":
    case "task_failed":
      return "text-rose-400";
    case "item_retry":
    case "item_waiting":
    case "task_cancelled":
      return "text-amber-300";
    default:
      return "text-slate-300";
  }
}

export function ExecutionConsole({ task, events }: ExecutionConsoleProps) {
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [events.length]);

  const total = task?.total ?? 0;
  const completed = task?.completed ?? 0;
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;

  return (
    <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 sm:p-5 space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Terminal className="w-4 h-4 text-indigo-500" />
          <h2 className="font-bold text-sm tracking-tight">实时执行进度与日志</h2>
        </div>
        {task && (
          <span className="text-xs font-mono text-slate-500 dark:text-slate-400">
            {completed}/{total} ({pct}%)
          </span>
        )}
      </div>

      {task && (
        <div className="space-y-2">
          <div className="w-full h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
            <div
              className={`h-full transition-all duration-300 ${
                task.status === "failed"
                  ? "bg-rose-500"
                  : task.status === "cancelled"
                    ? "bg-amber-500"
                    : "bg-indigo-600"
              }`}
              style={{ width: `${pct}%` }}
            />
          </div>
          <div className="flex items-center gap-4 text-[11px] text-slate-500 dark:text-slate-400">
            <span>成功: <strong className="text-emerald-600 dark:text-emerald-400">{task.succeeded}</strong></span>
            <span>失败: <strong className="text-rose-600 dark:text-rose-400">{task.failed}</strong></span>
            <span>跳过: <strong>{task.skipped}</strong></span>
          </div>
        </div>
      )}

      <div className="rounded-xl bg-slate-950 text-slate-200 p-3 h-64 overflow-y-auto font-mono text-[11px] leading-relaxed space-y-1">
        {events.length === 0 ? (
          <div className="text-slate-500">勾选左侧课程单元并点击「开始批量提交」，实时日志将在此显示...</div>
        ) : (
          events.map((ev) => {
            const time = new Date(ev.timestamp).toLocaleTimeString();
            return (
              <div key={ev.seq} className={eventColor(ev.type)}>
                <span className="text-slate-500 mr-2">[{time}]</span>
                <span>{ev.message}</span>
              </div>
            );
          })
        )}
        <div ref={endRef} />
      </div>
    </div>
  );
}
