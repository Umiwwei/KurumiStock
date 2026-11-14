import JwtService from "@/core/services/JwtService";
import { TRACEPARENT_HEADER, newTraceparent } from "@/core/services/traceparent";
import { routeTaskEvent } from "@/core/services/agent-task-events.mjs";

// 智能助手服务（agent/），接口说明见 agent/README.md「对话接口」和「任务接口（M2）」。
// 用户身份只靠登录拿到的 JWT（Authorization 头），请求体里不带 userId。
const AGENT_API_URL: string =
  import.meta.env.VITE_AGENT_API_URL || "http://localhost:8000";
const BACKEND_API_URL: string = import.meta.env.VITE_APP_API_URL || "http://localhost:8080";

// 登录 JWT 只发给 Java。委托凭据只存在内存里，换账号后不能复用。
let delegation: { login: string; token: string; expiresAt: number } | null = null;
let delegationRequest: { login: string; promise: Promise<string> } | null = null;
const fetchDelegation = async (login: string): Promise<string> => {
  const response = await fetch(`${BACKEND_API_URL.replace(/\/$/, "")}/api/v1/agent/delegations`, {
    method: "POST",
    headers: { Authorization: `Bearer ${login}`, [TRACEPARENT_HEADER]: newTraceparent() },
  });
  if (!response.ok) throw new AgentServiceError(
    response.status === 429 ? "too_many_requests" : response.status === 401 ? "unauthenticated" : "unavailable",
    response.status
  );
  const body = await response.json();
  if (typeof body.token !== "string" || typeof body.expiresAt !== "number" || JwtService.getToken() !== login) {
    throw new AgentServiceError("unauthenticated", 401);
  }
  delegation = { login, token: body.token, expiresAt: body.expiresAt };
  return body.token as string;
};
// fresh：创建后台任务（POST /v1/tasks）每次都换新的委托。Java 的任务授权按委托 jti 防重放，
// 同一个委托只能换给一个任务（ADR 0029），复用缓存的委托创建第二个任务会得到 409 task_grant_conflict。
const agentToken = async (fresh = false): Promise<string> => {
  const login = JwtService.getToken() ?? "";
  if (!login) throw new AgentServiceError("unauthenticated", 401);
  if (fresh) return fetchDelegation(login);
  if (delegation?.login === login && delegation.expiresAt > Date.now() / 1000 + 30) return delegation.token;
  if (delegationRequest?.login === login) return delegationRequest.promise;
  const promise = fetchDelegation(login);
  const pending = { login, promise };
  delegationRequest = pending;
  try {
    return await promise;
  } finally {
    if (delegationRequest === pending) delegationRequest = null;
  }
};

export interface AgentToolCall {
  name: string;
  args: Record<string, unknown>;
  ok: boolean;
  error: string | null;
}

/** RAG 引用来源（P2，D5）：帮助文档块 id、标题和余弦相似度分数。 */
export interface AgentCitation {
  id: string;
  title: string;
  score: number;
}

export interface AgentDone {
  answer: string;
  stop: "answered" | "output_limit" | "filtered";
  usage: { inputTokens: number; outputTokens: number; cachedTokens: number };
  toolCalls: AgentToolCall[];
  // 可选：RAG_ENABLED 开启、本轮检索有命中且回答里的引用编号都合法时才带；旧服务端没有这个字段
  citations?: AgentCitation[];
}

/** 任务接口（M2）的任务状态。 */
export type AgentTaskStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

/** GET /v1/tasks 的 status 过滤值。 */
export type AgentTaskListStatus = AgentTaskStatus | "active" | "all";

export interface AgentTaskUsage {
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
}

export interface AgentTaskProgress {
  status: string;
  step: number;
  toolCalls: number;
  usedTokens: number;
  limitTokens: number;
  elapsedMs: number;
}

export interface AgentHandlers {
  onMeta?: (data: { conversationId: string; prompt: string }) => void;
  onDelta?: (text: string) => void;
  onToolCall?: (data: { name: string; args: Record<string, unknown> }) => void;
  onToolResult?: (data: {
    name: string;
    ok: boolean;
    error: string | null;
  }) => void;
  // 任务事件流（/v1/tasks/{id}/events）的进度事件；/v1/chat 不会发
  onProgress?: (data: AgentTaskProgress) => void;
  // 服务重启后任务被恢复（ADR 0029 F2）：只用来提示用户，不改回答
  onRecovered?: (data: { count: number; fromCheckpoint: boolean }) => void;
  // 恢复时重启前推送的部分回答作废：清空已显示的回答，之后的 delta 从空开始累积
  onAnswerReset?: () => void;
  onDone?: (data: AgentDone) => void;
  // code 是错误码，文案由 agentMessages.ts 映射
  onError?: (code: string) => void;
}

const dispatch = (event: string, data: any, h: AgentHandlers): boolean => {
  switch (event) {
    case "meta":
      h.onMeta?.(data);
      return false;
    case "delta":
      h.onDelta?.(data.text);
      return false;
    case "tool_call":
      h.onToolCall?.(data);
      return false;
    case "tool_result":
      h.onToolResult?.(data);
      return false;
    case "progress":
      h.onProgress?.(data);
      return false;
    case "recovered":
      h.onRecovered?.(data);
      return false;
    case "answer_reset":
      h.onAnswerReset?.();
      return false;
    case "done":
      h.onDone?.(data);
      return true;
    case "error":
      h.onError?.(data.code);
      return true;
    default:
      return false;
  }
};

/** 解析一个 SSE 块（以空行分隔），返回事件名、data 和可选的 `id:`（任务事件的 seq）。 */
const parseBlock = (
  block: string
): { event: string; data: any; id: number | null } | null => {
  let event = "";
  let id: number | null = null;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("id:")) {
      const seq = Number(line.slice(3).trim());
      if (Number.isInteger(seq) && seq >= 0) id = seq;
    } else if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (!event) return null;
  try {
    return { event, data: data.length ? JSON.parse(data.join("\n")) : {}, id };
  } catch {
    return null;
  }
};

/**
 * SSE 文本缓冲：只对新读到的分块做 `\r\n` 归一化（`\r` 可能被切在两个分块之间，
 * 用 pendingCR 记住上一块末尾的 `\r`），避免每次读都对累计缓冲整体做 replace。
 */
const createSseBuffer = () => {
  let text = "";
  let pendingCR = false;
  return {
    get value(): string {
      return text;
    },
    set value(next: string) {
      text = next;
    },
    append(chunk: string): void {
      if (!chunk) return;
      let piece = pendingCR ? `\r${chunk}` : chunk;
      pendingCR = piece.endsWith("\r");
      if (pendingCR) piece = piece.slice(0, -1);
      text += piece.replace(/\r\n/g, "\n");
    },
  };
};

/**
 * 发一条消息，按 SSE 事件回调。最后一定会调用 onDone 或 onError 之一（被 signal 取消时除外）。
 * EventSource 不支持 POST 和自定义请求头，所以用 fetch 读流。
 */
export async function streamChat(
  message: string,
  conversationId: string | null,
  handlers: AgentHandlers,
  signal?: AbortSignal
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${AGENT_API_URL}/v1/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${await agentToken()}`,
        [TRACEPARENT_HEADER]: newTraceparent(),
      },
      body: JSON.stringify(
        conversationId ? { message, conversationId } : { message }
      ),
      signal,
    });
  } catch {
    if (!signal?.aborted) handlers.onError?.("network");
    return;
  }

  if (!response.ok || !response.body) {
    // 429 / 503 / 401 的响应体是 {"code": ...}；422 等其他错误没有 code
    let code = "internal";
    try {
      const body = await response.json();
      if (body && typeof body.code === "string") code = body.code;
    } catch {
      /* 响应体不是 JSON */
    }
    handlers.onError?.(code);
    return;
  }

  let finished = false;
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  try {
    reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    // 依次处理缓冲区里完整的事件块；收到 done / error 就结束
    const drain = (final: boolean): void => {
      let index: number;
      while (!finished && (index = buffer.indexOf("\n\n")) >= 0) {
        const parsed = parseBlock(buffer.slice(0, index));
        buffer = buffer.slice(index + 2);
        if (parsed && dispatch(parsed.event, parsed.data, handlers))
          finished = true;
      }
      // 流结束时最后一块可能没有以空行结尾
      if (final && !finished && buffer.trim()) {
        const parsed = parseBlock(buffer);
        buffer = "";
        if (parsed && dispatch(parsed.event, parsed.data, handlers))
          finished = true;
      }
    };
    while (!finished) {
      const { value, done } = await reader.read();
      // 先拼接再统一换行符：\r\n 可能被切在两个分块之间
      buffer = (
        buffer +
        (done ? decoder.decode() : decoder.decode(value, { stream: true }))
      ).replace(/\r\n/g, "\n");
      drain(done);
      if (done) break;
    }
  } catch (error) {
    if (signal?.aborted) return;
    if (error instanceof AgentServiceError) {
      handlers.onError?.(error.code);
      finished = true;
    }
  } finally {
    // 收到 done 后不再等服务端关连接
    reader?.cancel().catch(() => undefined);
  }
  if (!finished && !signal?.aborted) handlers.onError?.("network");
}

// ---- 任务接口（M2）：agent/README.md「任务接口（M2）」 ----

export interface AgentTaskCreated {
  taskId: string;
  conversationId: string;
  status: AgentTaskStatus;
}

/** GET /v1/tasks/{taskId} 的响应体。时间戳是 epoch 秒。 */
export interface AgentTaskDetail {
  taskId: string;
  conversationId: string;
  status: AgentTaskStatus;
  answer: string;
  stop: string | null;
  errorCode: string | null;
  usage: AgentTaskUsage;
  toolCalls: AgentToolCall[];
  lastEventSeq: number;
  createdAt: number;
  startedAt: number | null;
  finishedAt: number | null;
  cancelRequested: boolean;
  /** interrupted 的原因码（write_in_doubt、recover_limit ……），其他状态为 null；旧服务端没有这个字段。 */
  reason?: string | null;
}

/** GET /v1/tasks 的列表项（不含回答正文）。 */
export interface AgentTaskSummary {
  taskId: string;
  conversationId: string;
  status: AgentTaskStatus;
  createdAt: number;
  startedAt: number | null;
  finishedAt: number | null;
  lastEventSeq: number;
}

/** 事件流第一条 snapshot 事件的数据（注意：没有 stop 字段）。 */
export interface AgentTaskSnapshot {
  taskId: string;
  conversationId: string;
  status: AgentTaskStatus;
  partialAnswer: string;
  lastEventSeq: number;
  usage: AgentTaskUsage;
  toolCalls: AgentToolCall[];
  error: { code: string } | null;
}

export interface AgentTaskStreamOptions {
  /** 已收到的事件 seq，重连时作为 Last-Event-ID；0/不传表示从头开始（先靠 snapshot 恢复已生成内容）。 */
  after?: number;
  /** 每条连接的第一条 snapshot 事件，内容是服务端当前状态的权威快照。 */
  onSnapshot?: (snapshot: AgentTaskSnapshot) => void;
  /** 所有带 seq 的事件（snapshot 除外）在分发给 handlers 之前回调，便于统一处理/调试。 */
  onEvent?: (event: string, data: any) => void;
  handlers?: AgentHandlers;
  signal?: AbortSignal;
}

export interface AgentTaskStreamResult {
  /** 最后处理到的 seq，断线重连时作为 Last-Event-ID。 */
  lastEventSeq: number;
  /** 是否已经到终态（收到 done/error 事件，或 snapshot 显示任务已终态）。 */
  terminal: boolean;
  /** 终态事件名（done / error）；只有 snapshot 终态、没收到终态事件时为 null。 */
  terminalEvent: string | null;
  /** 终态错误码（error 事件的 code，或 snapshot.error.code）。 */
  errorCode: string | null;
  /** 被 signal 中止。 */
  aborted: boolean;
  /** 最后收到的 snapshot（刷新/断线恢复时用来回填界面）。 */
  snapshot: AgentTaskSnapshot | null;
}

/** 请求失败或事件流断开时抛出的错误；code 是服务端错误码（或 network / aborted）。 */
export class AgentServiceError extends Error {
  readonly code: string;
  readonly status: number;
  /** 事件流断开时已经处理到的 seq，重连时作为 Last-Event-ID。 */
  readonly lastEventSeq: number;

  constructor(code: string, status = 0, lastEventSeq = 0) {
    super(`agent service error: ${code}`);
    this.name = "AgentServiceError";
    this.code = code;
    this.status = status;
    this.lastEventSeq = lastEventSeq;
  }
}

const TERMINAL_TASK_STATUSES: AgentTaskStatus[] = [
  "completed",
  "failed",
  "cancelled",
  "interrupted",
];

export const isTerminalTaskStatus = (
  status: AgentTaskStatus | string
): boolean => TERMINAL_TASK_STATUSES.indexOf(status as AgentTaskStatus) >= 0;

const jsonHeaders = async (fresh = false): Promise<Record<string, string>> => ({
  Accept: "application/json",
  Authorization: `Bearer ${await agentToken(fresh)}`,
  [TRACEPARENT_HEADER]: newTraceparent(),
});

/**
 * 上报用户看到首字的耗时（ADR 0020）。只是观测数据，失败了也不影响对话。
 */
export const reportFirstDelta = (firstDeltaMs: number): void => {
  jsonHeaders().then((headers) => fetch(`${AGENT_API_URL}/v1/telemetry/client-timing`, {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ firstDeltaMs }),
    keepalive: true,
  })).catch(() => undefined);
};

const errorCodeOf = async (response: Response): Promise<string> => {
  // 错误体统一是 {"code": "..."}；422 校验错误等没有 code
  try {
    const body = await response.json();
    if (body && typeof body.code === "string") return body.code;
  } catch {
    /* 响应体不是 JSON */
  }
  return "internal";
};

interface JsonRequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  // 换一个新的委托（创建后台任务用，见 agentToken）
  freshDelegation?: boolean;
}

const requestJson = async <T>(
  path: string,
  options: JsonRequestOptions = {}
): Promise<T> => {
  let response: Response;
  try {
    response = await fetch(`${AGENT_API_URL}${path}`, {
      method: options.method ?? "GET",
      headers: {
        ...await jsonHeaders(options.freshDelegation),
        ...(options.body === undefined
          ? {}
          : { "Content-Type": "application/json" }),
        ...(options.headers ?? {}),
      },
      body:
        options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw new AgentServiceError("aborted");
    if (error instanceof AgentServiceError) throw error;
    throw new AgentServiceError("network");
  }
  if (!response.ok) {
    throw new AgentServiceError(await errorCodeOf(response), response.status);
  }
  try {
    return (await response.json()) as T;
  } catch {
    throw new AgentServiceError("internal", response.status);
  }
};

/**
 * 创建任务（POST /v1/tasks）。202 返回 {taskId, conversationId, status}。
 * 后端没开任务接口（AGENT_TASKS_ENABLED=false）时抛 code = tasks_disabled，
 * 上层据此回退到 streamChat（/v1/chat）。
 */
export async function createTask(
  message: string,
  conversationId: string | null,
  options: { idempotencyKey?: string; signal?: AbortSignal } = {}
): Promise<AgentTaskCreated> {
  const headers: Record<string, string> = {};
  if (options.idempotencyKey)
    headers["Idempotency-Key"] = options.idempotencyKey;
  return requestJson<AgentTaskCreated>("/v1/tasks", {
    method: "POST",
    headers,
    body: conversationId ? { message, conversationId } : { message },
    signal: options.signal,
    freshDelegation: true,
  });
}

/** 任务快照（GET /v1/tasks/{taskId}）。 */
export async function getTask(
  taskId: string,
  options: { signal?: AbortSignal } = {}
): Promise<AgentTaskDetail> {
  return requestJson<AgentTaskDetail>(
    `/v1/tasks/${encodeURIComponent(taskId)}`,
    {
      signal: options.signal,
    }
  );
}

/** 任务发现（GET /v1/tasks），默认只列 active（queued/running）。 */
export async function listTasks(
  status: AgentTaskListStatus = "active",
  options: { limit?: number; signal?: AbortSignal } = {}
): Promise<{ items: AgentTaskSummary[]; nextCursor: string | null }> {
  const query = [`status=${encodeURIComponent(status)}`];
  if (options.limit) query.push(`limit=${options.limit}`);
  return requestJson<{ items: AgentTaskSummary[]; nextCursor: string | null }>(
    `/v1/tasks?${query.join("&")}`,
    { signal: options.signal }
  );
}

/** 请求取消（DELETE /v1/tasks/{taskId}）：活动任务返回 cancelling，已终态返回当前状态。 */
export async function cancelTask(
  taskId: string,
  options: { signal?: AbortSignal } = {}
): Promise<{ taskId: string; status: string }> {
  return requestJson<{ taskId: string; status: string }>(
    `/v1/tasks/${encodeURIComponent(taskId)}`,
    { method: "DELETE", signal: options.signal }
  );
}

/**
 * 消费任务事件流（GET /v1/tasks/{taskId}/events，SSE）。
 *
 * GET SSE 必须用 fetch + Authorization 头：原生 EventSource 带不了鉴权头，也不能指定 Last-Event-ID
 * 以外的重连策略（这里要配合 query/header 的 after 语义做“先 snapshot 再回放”）。
 *
 * 事件处理：
 * - 第一条固定是 snapshot（没有 id 行），交给 onSnapshot；snapshot.lastEventSeq 是回放边界。
 * - 之后的事件都有 `id: <seq>`，按 handlers 分发（delta / tool_call / tool_result / progress / done / error）。
 * - 去重：seq <= snapshot.lastEventSeq 的回放事件已经包含在 snapshot.partialAnswer/状态里，不再分发，
 *   避免重连后把同一段内容重复渲染。
 * - 收到 done / error 后结束；网络断开不当作终态，抛 AgentServiceError("network") 交给上层用
 *   result.lastEventSeq 作为 Last-Event-ID 重连（任务在服务端继续执行）。
 * - 被 signal 中止时返回 aborted=true，不抛错。
 */
export async function streamTaskEvents(
  taskId: string,
  options: AgentTaskStreamOptions = {}
): Promise<AgentTaskStreamResult> {
  const handlers = options.handlers ?? {};
  const signal = options.signal;
  const initialSeq =
    typeof options.after === "number" &&
    Number.isFinite(options.after) &&
    options.after > 0
      ? Math.floor(options.after)
      : 0;
  const result: AgentTaskStreamResult = {
    lastEventSeq: initialSeq,
    terminal: false,
    terminalEvent: null,
    errorCode: null,
    aborted: false,
    snapshot: null,
  };

  let response: Response;
  try {
    response = await fetch(
      `${AGENT_API_URL}/v1/tasks/${encodeURIComponent(taskId)}/events`,
      {
        method: "GET",
        headers: {
          Accept: "text/event-stream",
          Authorization: `Bearer ${await agentToken()}`,
          [TRACEPARENT_HEADER]: newTraceparent(),
          // 断线重连：带回已收到的事件 seq（服务端先发 snapshot，再补发 seq > after 的事件）
          ...(initialSeq > 0 ? { "Last-Event-ID": String(initialSeq) } : {}),
        },
        signal,
      }
    );
  } catch (error) {
    if (signal?.aborted) {
      result.aborted = true;
      return result;
    }
    if (error instanceof AgentServiceError) throw error;
    throw new AgentServiceError("network", 0, initialSeq);
  }

  if (!response.ok || !response.body) {
    throw new AgentServiceError(
      await errorCodeOf(response),
      response.status,
      initialSeq
    );
  }

  let finished = false;
  // snapshot 的回放边界：seq <= 它的事件已经包含在 snapshot 里，不再分发（重连去重）
  let snapshotSeq = -1;
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  const buffer = createSseBuffer();

  const handleBlock = (block: string): void => {
    const parsed = parseBlock(block);
    if (!parsed) return; // 心跳 `: ping` 注释行
    if (parsed.event === "snapshot") {
      const snapshot = parsed.data as AgentTaskSnapshot;
      result.snapshot = snapshot;
      snapshotSeq =
        typeof snapshot.lastEventSeq === "number" ? snapshot.lastEventSeq : -1;
      result.lastEventSeq = Math.max(result.lastEventSeq, snapshotSeq);
      options.onSnapshot?.(snapshot);
      return;
    }
    if (parsed.id !== null) {
      result.lastEventSeq = Math.max(result.lastEventSeq, parsed.id);
    }
    // 重连去重：snapshot.partialAnswer 已包含 seq <= 边界的回放事件渲染出的内容，重复分发会重复追加
    // （含 answer_reset：它的效果已经在 snapshot 里）；回放里的 recovered 只提示，任务已终态就不提示了
    const route = routeTaskEvent(parsed.event, parsed.id, snapshotSeq);
    if (route === "skip") return;
    if (route === "notice") {
      if (!result.snapshot || !isTerminalTaskStatus(result.snapshot.status)) {
        handlers.onRecovered?.(parsed.data);
      }
      return;
    }
    options.onEvent?.(parsed.event, parsed.data);
    if (dispatch(parsed.event, parsed.data, handlers)) {
      finished = true;
      result.terminal = true;
      result.terminalEvent = parsed.event;
      if (parsed.event === "error") {
        result.errorCode =
          parsed.data && typeof parsed.data.code === "string"
            ? parsed.data.code
            : "internal";
      }
    }
  };

  const drain = (final: boolean): void => {
    let index: number;
    while (!finished && (index = buffer.value.indexOf("\n\n")) >= 0) {
      const block = buffer.value.slice(0, index);
      buffer.value = buffer.value.slice(index + 2);
      handleBlock(block);
    }
    // 流结束时最后一块可能没有以空行结尾
    if (final && !finished && buffer.value.trim()) {
      const block = buffer.value;
      buffer.value = "";
      handleBlock(block);
    }
  };

  try {
    reader = response.body.getReader();
    const decoder = new TextDecoder();
    for (;;) {
      let chunk = "";
      let done = false;
      try {
        const read = await reader.read();
        done = read.done;
        chunk = done
          ? decoder.decode()
          : decoder.decode(read.value, { stream: true });
      } catch {
        if (signal?.aborted) {
          result.aborted = true;
          return result;
        }
        // 读流出错 = 网络断：任务在服务端还在执行，不是终态，交给上层带上 seq 重连
        throw new AgentServiceError("network", 0, result.lastEventSeq);
      }
      buffer.append(chunk);
      // 注意：drain 里 handlers/onSnapshot/onEvent 抛出的异常不在这里捕获，原样向上抛：
      // 渲染回调抛错不是网络问题，不能被误判成断线而触发重连
      drain(done);
      if (finished || done) break;
    }
  } finally {
    // 收到终态后不再等服务端关连接
    reader?.cancel().catch(() => undefined);
  }

  if (result.aborted) return result;
  if (
    !finished &&
    result.snapshot &&
    isTerminalTaskStatus(result.snapshot.status)
  ) {
    // 任务在断线期间已经结束：服务端发完 snapshot（和回放事件）就关闭，不会再有实时的终态事件
    result.terminal = true;
    result.errorCode = result.snapshot.error?.code ?? null;
  }
  // 没有终态就关闭连接（也不是已终态任务）：按网络断线处理，交给上层用 Last-Event-ID 重连。
  // 有这条保证，调用方不需要再处理「流正常结束但没有终态」的情况。
  if (!finished && !result.terminal) {
    throw new AgentServiceError("network", 0, result.lastEventSeq);
  }
  return result;
}
