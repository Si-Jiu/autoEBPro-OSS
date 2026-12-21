import { useEffect, useRef, useState } from "react";
import type RFB from "@novnc/novnc";

interface VncLoginModalProps {
  wsPath: string;
  expiresIn: number;
  onCancel: () => void;
}

type VncStatus = "connecting" | "connected" | "finished" | "error";

export function VncLoginModal({ wsPath, expiresIn, onCancel }: VncLoginModalProps) {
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
            setStatus("finished");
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

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="远程浏览器人机验证"
    >
      <mdui-card
        variant="elevated"
        className="w-full max-w-4xl p-4 sm:p-5 block max-h-[95vh] overflow-y-auto"
      >
        <div className="flex items-center justify-between gap-3 mb-3">
          <div>
            <h2 className="text-base sm:text-lg font-semibold m-0">
              请在远程浏览器中完成人机验证
            </h2>
            <p
              className="text-xs mt-1 m-0"
              style={{ color: "rgb(var(--mdui-color-on-surface-variant))" }}
            >
              账号密码已自动填入。请点击画面中的「Verify you are human」复选框，
              验证通过后系统会自动提交登录。剩余时间 {minutes}:
              {String(seconds).padStart(2, "0")}
            </p>
          </div>
          <mdui-button variant="text" onClick={onCancel}>
            取消登录
          </mdui-button>
        </div>

        <div className="vnc-frame">
          <div ref={containerRef} className="vnc-viewport" />
          {status !== "connected" && (
            <div className="vnc-overlay">
              {status === "connecting" && "正在连接远程登录浏览器..."}
              {status === "finished" && "验证完成，正在登录并加载课程..."}
              {status === "error" && errorMessage}
            </div>
          )}
        </div>
      </mdui-card>
    </div>
  );
}
