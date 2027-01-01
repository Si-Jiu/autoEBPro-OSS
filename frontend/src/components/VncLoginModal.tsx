import { useEffect, useRef, useState } from "react";
import type RFB from "@novnc/novnc";

interface VncLoginModalProps {
  wsPath: string;
  expiresIn: number;
  completing: boolean;
  onComplete: () => void;
  onCancel: () => void;
}

type VncStatus = "connecting" | "connected" | "disconnected" | "error";

export function VncLoginModal({
  wsPath,
  expiresIn,
  completing,
  onComplete,
  onCancel,
}: VncLoginModalProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [status, setStatus] = useState<VncStatus>("connecting");
  const [errorMessage, setErrorMessage] = useState("");
  const [remaining, setRemaining] = useState(expiresIn);

  useEffect(() => {
    setRemaining(expiresIn);
    const timer = window.setInterval(() => {
      setRemaining((v) => Math.max(0, v - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [expiresIn]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let disposed = false;
    let client: RFB | null = null;
    let everConnected = false;

    setStatus("connecting");
    setErrorMessage("");

    const wsProtocol = window.location.protocol === "https:" ? "wss" : "ws";
    const wsUrl = `${wsProtocol}://${window.location.host}${wsPath}`;

    void import("@novnc/novnc")
      .then(({ default: RfbClass }) => {
        if (disposed) return;
        const rfb = new RfbClass(container, wsUrl, {
          wsProtocols: ["binary"],
        });
        client = rfb;
        rfb.scaleViewport = true;
        rfb.resizeSession = false;
        rfb.focusOnClick = true;

        rfb.addEventListener("connect", () => {
          if (disposed) return;
          everConnected = true;
          setStatus("connected");
        });

        rfb.addEventListener("disconnect", () => {
          if (disposed) return;
          if (everConnected) {
            setStatus("disconnected");
          } else {
            setStatus("error");
            setErrorMessage("无法连接到远程登录浏览器，请取消后重试");
          }
        });

        rfb.addEventListener("securityfailure", () => {
          if (disposed) return;
          setStatus("error");
          setErrorMessage("远程登录浏览器安全校验失败，请取消后重试");
        });
      })
      .catch(() => {
        if (disposed) return;
        setStatus("error");
        setErrorMessage("noVNC 组件加载失败，请刷新页面重试");
      });

    return () => {
      disposed = true;
      if (client) {
        try {
          client.disconnect();
        } catch {
          // Ignore disconnect errors
        }
      }
      container.innerHTML = "";
    };
  }, [wsPath]);

  const minutes = Math.floor(remaining / 60);
  const seconds = remaining % 60;
  const canComplete =
    !completing && status !== "connecting" && status !== "error";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="远程浏览器人工登录"
    >
      <mdui-card
        variant="elevated"
        className="w-full max-w-4xl p-4 sm:p-5 block max-h-[95vh] overflow-y-auto"
      >
        <div className="flex items-start justify-between gap-3 mb-3">
          <div>
            <h2 className="text-base sm:text-lg font-semibold m-0">
              请在远程浏览器中手动完成登录
            </h2>
            <p
              className="text-xs mt-1 m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              请在画面中手动输入账号密码，完成「Verify you are human」验证并点击登录一次。
              成功进入 Portal 后，点击「我已完成登录」，系统会安全关闭浏览器并捕获登录会话。
              剩余时间 {minutes}:{String(seconds).padStart(2, "0")}
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <mdui-button
              variant="text"
              disabled={completing || undefined}
              onClick={onCancel}
            >
              取消登录
            </mdui-button>
            <mdui-button
              variant="filled"
              disabled={!canComplete || undefined}
              loading={completing || undefined}
              onClick={onComplete}
            >
              我已完成登录
            </mdui-button>
          </div>
        </div>

        <div className="vnc-frame">
          <div ref={containerRef} className="vnc-viewport" />
          {(status !== "connected" || completing) && (
            <div className="vnc-overlay">
              {completing
                ? "正在安全关闭登录浏览器并捕获会话，请稍候..."
                : status === "connecting" && "正在连接远程登录浏览器..."}
              {!completing &&
                status === "disconnected" &&
                "远程登录画面已断开。若你已关闭登录浏览器，请点击「我已完成登录」继续。"}
              {!completing && status === "error" && errorMessage}
            </div>
          )}
        </div>
      </mdui-card>
    </div>
  );
}
