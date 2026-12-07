import { useEffect, useRef } from "react";
import type { TaskEvent, TaskSummaryResponse } from "../types";

interface ExecutionConsoleProps {
  task: TaskSummaryResponse | null;
  events: TaskEvent[];
}

function eventStyle(type: string): { color?: string; fontWeight?: number } {
  switch (type) {
    case "item_succeeded":
    case "task_finished":
      return { color: "#6ee7b7", fontWeight: 600 };
    case "item_failed":
    case "task_failed":
      return { color: "#fda4af", fontWeight: 600 };
    case "item_retry":
    case "item_waiting":
    case "task_cancelled":
      return { color: "#fcd34d" };
    default:
      return {};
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
    <mdui-card variant="outlined" className="w-full p-4 sm:p-5 space-y-3 block">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <mdui-icon-terminal
            style={{
              fontSize: "1.125rem",
              color: "rgb(var(--mdui-color-primary))",
            }}
          />
          <h2 className="font-semibold text-sm tracking-tight m-0">
            实时执行进度与日志
          </h2>
        </div>
        {task && (
          <span
            className="text-xs font-mono"
            style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
          >
            {completed}/{total} ({pct}%)
          </span>
        )}
      </div>

      {task && (
        <div className="space-y-2.5">
          <mdui-linear-progress
            max={100}
            value={pct}
            style={
              task.status === "failed"
                ? ({
                    "--mdui-color-primary": "var(--mdui-color-error)",
                  } as Record<string, string>)
                : undefined
            }
          />
          <div className="flex flex-wrap items-center gap-2">
            <span className="md3-pill md3-pill-primary">
              成功 {task.succeeded}
            </span>
            <span className="md3-pill md3-pill-error">
              失败 {task.failed}
            </span>
            <span className="md3-pill md3-pill-muted">
              跳过 {task.skipped}
            </span>
          </div>
        </div>
      )}

      <div className="md3-log-box">
        {events.length === 0 ? (
          <div style={{ opacity: 0.65 }}>
            勾选左侧课程单元并点击「开始批量提交」，实时日志将在此显示...
          </div>
        ) : (
          events.map((ev) => {
            const time = new Date(ev.timestamp).toLocaleTimeString();
            return (
              <div key={ev.seq} style={eventStyle(ev.type)}>
                <span style={{ opacity: 0.6, marginRight: "0.5rem" }}>
                  [{time}]
                </span>
                <span>{ev.message}</span>
              </div>
            );
          })
        )}
        <div ref={endRef} />
      </div>
    </mdui-card>
  );
}
