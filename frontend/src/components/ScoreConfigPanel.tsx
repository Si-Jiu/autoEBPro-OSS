import { Play, Square } from "lucide-react";
import type { TaskConfig } from "../types";

interface ScoreConfigPanelProps {
  config: TaskConfig;
  selectedCount: number;
  running: boolean;
  onChange: (next: TaskConfig) => void;
  onStart: () => void;
  onCancel: () => void;
}

export function ScoreConfigPanel({
  config,
  selectedCount,
  running,
  onChange,
  onStart,
  onCancel,
}: ScoreConfigPanelProps) {
  return (
    <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 sm:p-5 space-y-5">
      <div className="flex items-center justify-between">
        <h2 className="font-bold text-sm tracking-tight">提交参数配置</h2>
        <span className="text-xs font-medium text-indigo-600 dark:text-indigo-400">
          已选 {selectedCount} 项
        </span>
      </div>

      {/* Target Score */}
      <div className="space-y-2">
        <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
          目标分数 (0 - 100)
        </label>
        <div className="grid grid-cols-2 gap-2 text-xs">
          <button
            type="button"
            disabled={running}
            onClick={() => onChange({ ...config, score_mode: "fixed" })}
            className={`py-1.5 rounded-lg border font-medium cursor-pointer transition-colors ${
              config.score_mode === "fixed"
                ? "border-indigo-500 bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300"
                : "border-slate-200 dark:border-slate-700"
            }`}
          >
            固定分数
          </button>
          <button
            type="button"
            disabled={running}
            onClick={() => onChange({ ...config, score_mode: "random" })}
            className={`py-1.5 rounded-lg border font-medium cursor-pointer transition-colors ${
              config.score_mode === "random"
                ? "border-indigo-500 bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300"
                : "border-slate-200 dark:border-slate-700"
            }`}
          >
            随机区间
          </button>
        </div>
        {config.score_mode === "fixed" ? (
          <input
            type="number"
            min={0}
            max={100}
            disabled={running}
            value={config.score_fixed}
            onChange={(e) =>
              onChange({
                ...config,
                score_fixed: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
              })
            }
            className="w-full px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
          />
        ) : (
          <div className="grid grid-cols-2 gap-2">
            <input
              type="number"
              min={0}
              max={100}
              disabled={running}
              value={config.score_min}
              onChange={(e) =>
                onChange({
                  ...config,
                  score_min: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                })
              }
              placeholder="最小"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
            />
            <input
              type="number"
              min={0}
              max={100}
              disabled={running}
              value={config.score_max}
              onChange={(e) =>
                onChange({
                  ...config,
                  score_max: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                })
              }
              placeholder="最大"
              className="w-full px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
            />
          </div>
        )}
      </div>

      {/* Lesson Status */}
      <div className="space-y-2">
        <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
          完成状态 (cmi.core.lesson_status)
        </label>
        <select
          disabled={running}
          value={config.lesson_status}
          onChange={(e) =>
            onChange({
              ...config,
              lesson_status: e.target.value as "completed" | "incomplete",
            })
          }
          className="w-full px-3 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm"
        >
          <option value="completed">completed (已完成)</option>
          <option value="incomplete">incomplete (进行中)</option>
        </select>
      </div>

      {/* Delay & Retry */}
      <div className="grid grid-cols-3 gap-2">
        <div>
          <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-300 mb-1">
            最小间隔(s)
          </label>
          <input
            type="number"
            min={0}
            max={3600}
            step={0.5}
            disabled={running}
            value={config.delay_min_sec}
            onChange={(e) =>
              onChange({
                ...config,
                delay_min_sec: Math.max(0, Number(e.target.value) || 0),
              })
            }
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
          />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-300 mb-1">
            最大间隔(s)
          </label>
          <input
            type="number"
            min={0}
            max={3600}
            step={0.5}
            disabled={running}
            value={config.delay_max_sec}
            onChange={(e) =>
              onChange({
                ...config,
                delay_max_sec: Math.max(0, Number(e.target.value) || 0),
              })
            }
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
          />
        </div>
        <div>
          <label className="block text-[11px] font-semibold text-slate-600 dark:text-slate-300 mb-1">
            重试次数
          </label>
          <input
            type="number"
            min={0}
            max={5}
            disabled={running}
            value={config.max_retries}
            onChange={(e) =>
              onChange({
                ...config,
                max_retries: Math.max(0, Math.min(5, Number(e.target.value) || 0)),
              })
            }
            className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-sm font-mono"
          />
        </div>
      </div>

      {/* Action Buttons */}
      <div className="pt-1 flex gap-2">
        {!running ? (
          <button
            type="button"
            disabled={selectedCount === 0}
            onClick={onStart}
            className="w-full py-2.5 px-4 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 dark:disabled:bg-slate-800 text-white disabled:text-slate-500 font-semibold text-sm flex items-center justify-center gap-2 transition-colors cursor-pointer disabled:cursor-not-allowed"
          >
            <Play className="w-4 h-4" />
            开始批量提交 ({selectedCount})
          </button>
        ) : (
          <button
            type="button"
            onClick={onCancel}
            className="w-full py-2.5 px-4 rounded-xl bg-rose-600 hover:bg-rose-700 text-white font-semibold text-sm flex items-center justify-center gap-2 transition-colors cursor-pointer"
          >
            <Square className="w-4 h-4" />
            停止任务
          </button>
        )}
      </div>
    </div>
  );
}
