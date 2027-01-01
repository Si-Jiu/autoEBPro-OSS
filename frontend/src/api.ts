import type {
  BrowserStartResponse,
  HostingStatusResponse,
  HostingUpdate,
  LessonsResponse,
  LoginResponse,
  SessionStatusResponse,
  TaskConfig,
  TaskEvent,
  TaskLessonTarget,
  TaskSummaryResponse,
} from "./types";

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

const ERROR_MESSAGES: Record<string, string> = {
  INVALID_CREDENTIALS: "账号或密码错误，请核对后重试",
  TURNSTILE_FAILED: "人机验证未通过或已过期，请重新登录并在浏览器窗口中完成验证",
  BROWSER_LOGIN_ERROR: "登录浏览器窗口启动失败或等待超时，请重试",
  RATE_LIMITED: "登录或请求过于频繁，请稍后再试",
  DUPLICATE_LOGIN: "账号已在其他设备登录，当前会话已失效",
  SESSION_EXPIRED: "登录会话已过期或失效，请重新登录",
  SYSTEM_MAINTENANCE: "Wiseman 平台正在系统维护中，请稍后再试",
  UPSTREAM_ERROR: "上游 Wiseman 接口响应异常，请稍后重试",
  TASK_CONFLICT: "当前会话已有正在运行的刷分任务",
  VALIDATION_ERROR: "提交参数不合法，请检查输入",
  NOT_FOUND: "请求的资源或任务不存在",
  HOSTING_DISABLED: "账号托管当前不可用，请检查服务端配置",
  HOSTING_CONFLICT: "托管任务正在执行中，请稍后再试",
  HOSTING_NOT_FOUND: "当前账号尚未开启账号托管",
  HOSTING_REAUTH_REQUIRED: "登录凭证已失效，请重新登录后恢复托管",
};

export function formatApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "VALIDATION_ERROR" && err.message) {
      return err.message;
    }
    return ERROR_MESSAGES[err.code] ?? err.message;
  }
  if (err instanceof Error) {
    return err.message;
  }
  return "发生未知错误";
}

async function requestJson<T>(
  url: string,
  options: RequestInit = {},
  sessionToken?: string | null
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (sessionToken) {
    headers.set("X-Session-Token", sessionToken);
  }

  const resp = await fetch(url, { ...options, headers });
  const text = await resp.text();
  let parsed: Record<string, unknown> | null = null;
  if (text) {
    try {
      parsed = JSON.parse(text) as Record<string, unknown>;
    } catch {
      parsed = null;
    }
  }

  if (!resp.ok) {
    const errObj =
      parsed && typeof parsed.error === "object" && parsed.error !== null
        ? (parsed.error as Record<string, unknown>)
        : null;
    const code = typeof errObj?.code === "string" ? errObj.code : "UPSTREAM_ERROR";
    const msg =
      typeof errObj?.message === "string"
        ? errObj.message
        : `HTTP ${resp.status}`;
    throw new ApiError(code, msg, resp.status);
  }

  return parsed as T;
}

export interface DirectLoginOptions {
  turnstileToken?: string;
  turnstileStatus?: "success" | "error" | "expired" | "timeout";
  turnstileErrorCode?: string;
  signal?: AbortSignal;
}

export function loginWiseman(
  username: string,
  password: string,
  options: DirectLoginOptions = {}
): Promise<LoginResponse> {
  // Tokens are supplied per request and never cached or reused client-side.
  const turnstileToken = options.turnstileToken?.trim();
  return requestJson<LoginResponse>("/api/auth/login", {
    method: "POST",
    signal: options.signal,
    body: JSON.stringify({
      username,
      password,
      ...(turnstileToken ? { turnstile_token: turnstileToken } : {}),
      ...(options.turnstileStatus
        ? { turnstile_status: options.turnstileStatus }
        : {}),
      ...(options.turnstileErrorCode
        ? { turnstile_error_code: options.turnstileErrorCode }
        : {}),
    }),
  });
}

export function startBrowserLogin(username: string): Promise<BrowserStartResponse> {
  return requestJson<BrowserStartResponse>("/api/auth/browser/start", {
    method: "POST",
    body: JSON.stringify({ username }),
  });
}

export function completeBrowserLogin(
  sessionId: string,
  signal?: AbortSignal
): Promise<LoginResponse> {
  return requestJson<LoginResponse>(
    `/api/auth/browser/${encodeURIComponent(sessionId)}/complete`,
    { method: "POST", signal }
  );
}

export function cancelBrowserLogin(sessionId: string): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>(
    `/api/auth/browser/${encodeURIComponent(sessionId)}/cancel`,
    { method: "POST" }
  );
}

export function logoutWiseman(sessionToken: string): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>(
    "/api/auth/logout",
    { method: "POST" },
    sessionToken
  );
}

export function getSessionStatus(sessionToken: string): Promise<SessionStatusResponse> {
  return requestJson<SessionStatusResponse>(
    "/api/session/status",
    { method: "GET" },
    sessionToken
  );
}

export function fetchLessons(
  sessionToken: string,
  params: { levelId?: string | null; programmeId?: string | null } = {}
): Promise<LessonsResponse> {
  const qs = new URLSearchParams();
  if (params.levelId) qs.set("level_id", params.levelId);
  if (params.programmeId) qs.set("programme_id", params.programmeId);
  const query = qs.toString();
  return requestJson<LessonsResponse>(
    `/api/courses/lessons${query ? `?${query}` : ""}`,
    { method: "GET" },
    sessionToken
  );
}

export function createScoringTask(
  sessionToken: string,
  lessons: TaskLessonTarget[],
  config: TaskConfig
): Promise<TaskSummaryResponse> {
  return requestJson<TaskSummaryResponse>(
    "/api/tasks",
    {
      method: "POST",
      body: JSON.stringify({ lessons, config }),
    },
    sessionToken
  );
}

export function getTaskSummary(
  sessionToken: string,
  taskId: string
): Promise<TaskSummaryResponse> {
  return requestJson<TaskSummaryResponse>(
    `/api/tasks/${encodeURIComponent(taskId)}`,
    { method: "GET" },
    sessionToken
  );
}

export function cancelScoringTask(
  sessionToken: string,
  taskId: string
): Promise<TaskSummaryResponse> {
  return requestJson<TaskSummaryResponse>(
    `/api/tasks/${encodeURIComponent(taskId)}/cancel`,
    { method: "POST" },
    sessionToken
  );
}

export function getHosting(sessionToken: string): Promise<HostingStatusResponse> {
  return requestJson<HostingStatusResponse>(
    "/api/hosting",
    { method: "GET" },
    sessionToken
  );
}

export function updateHosting(
  sessionToken: string,
  payload: HostingUpdate
): Promise<HostingStatusResponse> {
  return requestJson<HostingStatusResponse>(
    "/api/hosting",
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
    sessionToken
  );
}

export function runHostingNow(sessionToken: string): Promise<HostingStatusResponse> {
  return requestJson<HostingStatusResponse>(
    "/api/hosting/run-now",
    { method: "POST" },
    sessionToken
  );
}

export function deleteHosting(sessionToken: string): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>(
    "/api/hosting",
    { method: "DELETE" },
    sessionToken
  );
}

export async function streamTaskEvents(
  taskId: string,
  sessionToken: string,
  onEvent: (event: TaskEvent) => void,
  signal: AbortSignal
): Promise<void> {
  const resp = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/events`, {
    method: "GET",
    headers: {
      "X-Session-Token": sessionToken,
      Accept: "text/event-stream",
    },
    signal,
  });

  if (!resp.ok || !resp.body) {
    throw new ApiError("UPSTREAM_ERROR", `SSE 连接失败 (${resp.status})`, resp.status);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIndex = buffer.indexOf("\n\n");
    while (sepIndex !== -1) {
      const rawBlock = buffer.slice(0, sepIndex);
      buffer = buffer.slice(sepIndex + 2);
      sepIndex = buffer.indexOf("\n\n");

      const dataLines: string[] = [];
      for (const line of rawBlock.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("data: ")) {
          dataLines.push(line.slice(6));
        }
      }
      if (dataLines.length > 0) {
        try {
          const evt = JSON.parse(dataLines.join("\n")) as TaskEvent;
          onEvent(evt);
        } catch {
          // Ignore malformed keepalive or partial chunks
        }
      }
    }
  }
}
