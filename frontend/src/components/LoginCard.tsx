import { useState, type FormEvent } from "react";
import { MduiTextField } from "./MduiControls";

interface LoginCardProps {
  loading: boolean;
  error: string | null;
  dark: boolean;
  onToggleTheme: () => void;
  onSubmit: (username: string, password: string) => void;
}

export function LoginCard({
  loading,
  error,
  dark,
  onToggleTheme,
  onSubmit,
}: LoginCardProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const u = username.trim();
    if (!u || !password) {
      setLocalError("请输入 Wiseman 账号与密码");
      return;
    }
    setLocalError(null);
    onSubmit(u, password);
  };

  const displayError = localError || error;

  return (
    <div className="md3-surface-page flex flex-col items-center justify-center p-4">
      <div className="fixed top-4 right-4 z-20">
        <mdui-tooltip content={dark ? "切换至浅色主题" : "切换至深色主题"}>
          <mdui-button-icon
            variant="outlined"
            onClick={onToggleTheme}
            aria-label="切换主题"
          >
            {dark ? <mdui-icon-light-mode /> : <mdui-icon-dark-mode />}
          </mdui-button-icon>
        </mdui-tooltip>
      </div>

      <mdui-card variant="elevated" className="w-full max-w-md p-7 sm:p-8 block">
        <div className="flex items-center gap-3.5 mb-6">
          <div
            className="w-12 h-12 rounded-2xl flex items-center justify-center font-bold text-lg shadow-sm"
            style={{
              backgroundColor: "rgb(var(--mdui-color-primary))",
              color: "rgb(var(--mdui-color-on-primary))",
            }}
          >
            EB
          </div>
          <div>
            <h1 className="text-xl font-semibold tracking-tight m-0">
              Wiseman Auto Score
            </h1>
            <p
              className="text-xs mt-0.5 m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              纯 HTTP SCORM 1.2 自动化课程控制台
            </p>
          </div>
        </div>

        {displayError && (
          <div role="alert" className="md3-alert-error mb-5">
            <mdui-icon-error-outline style={{ fontSize: "1.125rem", flexShrink: 0 }} />
            <span>{displayError}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <MduiTextField
            id="wiseman-username"
            label="Wiseman 账号"
            placeholder="例如 s2240003@school.edu.hk 或 hkcnp..."
            value={username}
            type="text"
            variant="outlined"
            autocomplete="username"
            disabled={loading}
            clearable
            className="w-full block"
            onInputValue={setUsername}
          >
            <mdui-icon-person slot="icon" />
          </MduiTextField>

          <MduiTextField
            id="wiseman-password"
            label="密码"
            placeholder="输入登录密码"
            value={password}
            type="password"
            variant="outlined"
            autocomplete="current-password"
            disabled={loading}
            togglePassword
            className="w-full block"
            onInputValue={setPassword}
          >
            <mdui-icon-lock slot="icon" />
          </MduiTextField>

          <div className="pt-1">
            <mdui-button
              type="submit"
              variant="filled"
              full-width
              loading={loading || undefined}
              disabled={loading || undefined}
            >
              <mdui-icon-login slot="icon" />
              {loading ? "正在登录并拉取课程..." : "登录并加载课程"}
            </mdui-button>
          </div>
        </form>

        <mdui-divider className="my-5 block" />

        <div
          className="flex items-start gap-2.5 text-xs leading-relaxed"
          style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
        >
          <mdui-icon-verified-user
            style={{
              fontSize: "1.05rem",
              flexShrink: 0,
              marginTop: "0.1rem",
              color: "rgb(var(--mdui-color-primary))",
            }}
          />
          <span>
            账号密码仅在登录瞬间于内存中使用，不会落盘持久化；会话 Cookie
            保存在独立临时内存容器中，退出或超时后自动销毁。
          </span>
        </div>
      </mdui-card>
    </div>
  );
}
