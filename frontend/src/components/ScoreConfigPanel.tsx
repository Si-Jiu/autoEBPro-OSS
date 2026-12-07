import type { TaskConfig } from "../types";
import { MduiSegmentedGroup, MduiSelect, MduiTextField } from "./MduiControls";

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
    <mdui-card variant="elevated" className="w-full p-4 sm:p-5 space-y-4 block">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <mdui-icon-tune
            style={{
              fontSize: "1.125rem",
              color: "rgb(var(--mdui-color-primary))",
            }}
          />
          <h2 className="font-semibold text-sm tracking-tight m-0">
            提交参数配置
          </h2>
        </div>
        <span className="md3-pill md3-pill-primary">已选 {selectedCount} 项</span>
      </div>

      {/* Target Score */}
      <div className="space-y-2.5">
        <span
          className="block text-xs font-medium"
          style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
        >
          目标分数 (0 - 100)
        </span>
        <MduiSegmentedGroup
          value={config.score_mode}
          fullWidth
          disabled={running}
          onChangeValue={(mode) =>
            onChange({ ...config, score_mode: mode as "fixed" | "random" })
          }
        >
          <mdui-segmented-button value="fixed">固定分数</mdui-segmented-button>
          <mdui-segmented-button value="random">随机区间</mdui-segmented-button>
        </MduiSegmentedGroup>

        {config.score_mode === "fixed" ? (
          <MduiTextField
            type="number"
            label="分数"
            min={0}
            max={100}
            disabled={running}
            value={String(config.score_fixed)}
            className="w-full block"
            onInputValue={(v) =>
              onChange({
                ...config,
                score_fixed: Math.max(0, Math.min(100, Number(v) || 0)),
              })
            }
          />
        ) : (
          <div className="grid grid-cols-2 gap-2.5">
            <MduiTextField
              type="number"
              label="最低分"
              min={0}
              max={100}
              disabled={running}
              value={String(config.score_min)}
              className="w-full block"
              onInputValue={(v) =>
                onChange({
                  ...config,
                  score_min: Math.max(0, Math.min(100, Number(v) || 0)),
                })
              }
            />
            <MduiTextField
              type="number"
              label="最高分"
              min={0}
              max={100}
              disabled={running}
              value={String(config.score_max)}
              className="w-full block"
              onInputValue={(v) =>
                onChange({
                  ...config,
                  score_max: Math.max(0, Math.min(100, Number(v) || 0)),
                })
              }
            />
          </div>
        )}
      </div>

      {/* Lesson Status */}
      <MduiSelect
        label="完成状态 (cmi.core.lesson_status)"
        value={config.lesson_status}
        variant="outlined"
        disabled={running}
        className="w-full block"
        onChangeValue={(val) =>
          onChange({
            ...config,
            lesson_status: (val === "incomplete" ? "incomplete" : "completed"),
          })
        }
      >
        <mdui-menu-item value="completed">completed (已完成)</mdui-menu-item>
        <mdui-menu-item value="incomplete">incomplete (进行中)</mdui-menu-item>
      </MduiSelect>

      {/* Delay & Retry */}
      <div className="grid grid-cols-3 gap-2">
        <MduiTextField
          type="number"
          label="最小间隔(s)"
          min={0}
          max={3600}
          step={0.5}
          disabled={running}
          value={String(config.delay_min_sec)}
          className="w-full block"
          onInputValue={(v) =>
            onChange({
              ...config,
              delay_min_sec: Math.max(0, Number(v) || 0),
            })
          }
        />
        <MduiTextField
          type="number"
          label="最大间隔(s)"
          min={0}
          max={3600}
          step={0.5}
          disabled={running}
          value={String(config.delay_max_sec)}
          className="w-full block"
          onInputValue={(v) =>
            onChange({
              ...config,
              delay_max_sec: Math.max(0, Number(v) || 0),
            })
          }
        />
        <MduiTextField
          type="number"
          label="重试次数"
          min={0}
          max={5}
          disabled={running}
          value={String(config.max_retries)}
          className="w-full block"
          onInputValue={(v) =>
            onChange({
              ...config,
              max_retries: Math.max(0, Math.min(5, Number(v) || 0)),
            })
          }
        />
      </div>

      {/* Action Buttons */}
      <div className="pt-1">
        {!running ? (
          <mdui-button
            variant="filled"
            full-width
            disabled={selectedCount === 0 || undefined}
            onClick={onStart}
          >
            <mdui-icon-play-arrow slot="icon" />
            开始批量提交 ({selectedCount})
          </mdui-button>
        ) : (
          <mdui-button
            variant="filled"
            full-width
            onClick={onCancel}
            style={{
              "--mdui-color-primary": "var(--mdui-color-error)",
              "--mdui-color-on-primary": "var(--mdui-color-on-error)",
            } as Record<string, string>}
          >
            <mdui-icon-stop slot="icon" />
            停止任务
          </mdui-button>
        )}
      </div>
    </mdui-card>
  );
}
