import axios from "axios";
import JwtService from "@/core/services/JwtService";
import {
  TRACEPARENT_HEADER,
  newTraceparent,
} from "@/core/services/traceparent";
import type { RequireKeys, Schemas } from "./contract";

// 站内通知接口（后端 /api/notifications，用户从 JWT 取，路径里没有 userId）。
// 分页规则：按 notificationId 倒序，before 是上一页最后一条的 notificationId（不包含），
// 返回条数小于 limit 表示没有更多。

// 类型来自契约（generated/openapi.d.ts）。契约没标 required、type 也没声明枚举取值，
// 所以用 RequireKeys 重新断言必填字段，type 在这里收窄（见 PR 描述里的契约缺口）。

export type NotificationType = "ORDER_FILLED" | "ORDER_CANCELLED";

/** createTime 是 ISO-8601 带时区，例如 2026-11-09T09:30:00+08:00 */
export type NotificationDto = Omit<
  RequireKeys<
    Schemas["NotificationDto"],
    "notificationId" | "title" | "content" | "isRead" | "createTime"
  >,
  "type"
> & { type: NotificationType };

export type UnreadCount = RequireKeys<Schemas["UnreadCount"], "count">;

/** 全部已读的返回：本次标记的条数 */
export type ReadAllResult = RequireKeys<Schemas["ReadAllResult"], "count">;

/** 本人通知，倒序；unread=true 时只取未读 */
export const listNotifications = (
  limit: number,
  before?: number,
  unread?: boolean
) =>
  axios
    .get<NotificationDto[]>("/api/notifications", {
      params: { limit, before, unread },
    })
    .then((r) => r.data ?? []);

/** 未读条数 */
export const unreadCount = () =>
  axios
    .get<UnreadCount>("/api/notifications/unread-count")
    .then((r) => r.data?.count ?? 0);

/** 标记一条已读（只能标记自己的） */
export const markRead = (notificationId: number) =>
  axios.put(`/api/notifications/${notificationId}/read`);

/** 全部标为已读，返回本次标记的条数 */
export const markAllRead = () =>
  axios
    .post<ReadAllResult>("/api/notifications/read-all")
    .then((r) => r.data?.count ?? 0);

// —— 实时推送（ADR 0023）——
// GET /api/notifications/stream，用户身份只在 JWT 里：EventSource 不能自定义请求头，
// 所以用 fetch 手动读流（和 AgentService 的做法一致）。
// 帧格式：`id:<eventId>` + `event:notification` + `data:<NotificationDto JSON>`，空行结束；
// 以 `:` 开头的行是注释（建连的 `: connected`、心跳的 `: ping`），跳过即可。
// 推送发生在后端事务提交之后，所以收到的通知一定已经落库；断线期间漏掉的由 60 秒轮询兜底。

const API_BASE_URL: string = import.meta.env.VITE_APP_API_URL || "";

/** 后端约定的 SSE event 名，只处理这个名字的帧 */
export const NOTIFICATION_EVENT = "notification";

/** 重连退避：1s 起、每次翻倍、封顶 30s；收到服务端任何一帧就重置 */
const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30_000;

export type NotificationStreamErrorKind =
  | "network"
  | "unauthorized"
  | "disabled"
  | "http";

export class NotificationStreamError extends Error {
  readonly kind: NotificationStreamErrorKind;
  /** HTTP 状态码；网络层失败时为 0 */
  readonly status: number;

  constructor(kind: NotificationStreamErrorKind, message: string, status = 0) {
    super(message);
    this.name = "NotificationStreamError";
    this.kind = kind;
    this.status = status;
  }
}

export interface NotificationStreamHandlers {
  /** 收到一条推送。eventId 是帧里的 `id:`，可用于排查/对账 */
  onNotification: (
    notification: NotificationDto,
    eventId: string | null
  ) => void;
  /** 每次连接失败（含正式关闭）回调一次；重连由 streamNotifications 自己负责 */
  onError?: (error: NotificationStreamError) => void;
}

export interface StreamNotificationsOptions {
  signal?: AbortSignal;
  /** 便于测试注入 */
  fetchImpl?: typeof fetch;
  /** 退避的起始间隔，测试用 */
  baseDelayMs?: number;
}

interface SseFrame {
  event: string;
  id: string | null;
  data: NotificationDto | null;
}

/** 解析一个事件块（不含结尾空行）；注释行和坏 JSON 都返回 null */
function parseFrame(block: string): SseFrame | null {
  let event = "";
  let id: string | null = null;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    // `:` 开头是注释：建连的 `: connected`、心跳的 `: ping`，直接丢
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("id:")) id = line.slice(3).trim() || null;
    else if (line.startsWith("event:")) event = line.slice(6).trim();
    // SSE 规定字段值前面最多有一个空格
    else if (line.startsWith("data:"))
      data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(data.join("\n"));
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") return null;
  return { event, id, data: parsed as NotificationDto };
}

const sleep = (ms: number, signal?: AbortSignal): Promise<void> =>
  new Promise((resolve) => {
    if (signal?.aborted) {
      resolve();
      return;
    }
    const finish = () => {
      window.clearTimeout(timer);
      signal?.removeEventListener("abort", finish);
      resolve();
    };
    const timer = window.setTimeout(finish, ms);
    signal?.addEventListener("abort", finish, { once: true });
  });

/** 开一条连接读到断为止；正常关闭也按失败抛出，交给调用方退避重连 */
async function openNotificationStream(
  handlers: NotificationStreamHandlers,
  options: {
    fetchImpl: typeof fetch;
    signal?: AbortSignal;
    lastEventId: string | null;
    onFrame: () => void;
    onEventId: (id: string) => void;
  }
): Promise<void> {
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
    Authorization: `Bearer ${JwtService.getToken() ?? ""}`,
    [TRACEPARENT_HEADER]: newTraceparent(),
  };
  // 标准的 SSE 重连头；后端目前不做补齐，但带上没有副作用
  if (options.lastEventId) headers["Last-Event-ID"] = options.lastEventId;

  let response: Response;
  try {
    response = await options.fetchImpl(
      `${API_BASE_URL}/api/notifications/stream`,
      {
        method: "GET",
        headers,
        cache: "no-store",
        signal: options.signal,
      }
    );
  } catch {
    if (options.signal?.aborted) return;
    throw new NotificationStreamError("network", "实时推送连接失败");
  }

  if (!response.ok || !response.body) {
    const kind: NotificationStreamErrorKind =
      response.status === 401
        ? "unauthorized"
        : response.status === 503
        ? "disabled"
        : "http";
    throw new NotificationStreamError(
      kind,
      `实时推送不可用（HTTP ${response.status}）`,
      response.status
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      // 按 \n\n 切块；\r\n 统一成 \n，块可能跨 chunk，所以 buffer 留在循环外
      buffer = (
        buffer +
        (done ? decoder.decode() : decoder.decode(value, { stream: true }))
      ).replace(/\r\n/g, "\n");
      let index: number;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        options.onFrame();
        const frame = parseFrame(block);
        if (!frame) continue;
        if (frame.id) options.onEventId(frame.id);
        if (frame.event === NOTIFICATION_EVENT && frame.data) {
          handlers.onNotification(frame.data, frame.id);
        }
      }
      if (done) break;
    }
  } catch {
    if (options.signal?.aborted) return;
    throw new NotificationStreamError("network", "实时推送连接中断");
  } finally {
    reader.cancel().catch(() => undefined);
  }
  if (!options.signal?.aborted) {
    throw new NotificationStreamError("network", "实时推送连接已关闭");
  }
}

/**
 * 订阅实时推送，断线自动指数退避重连，直到 signal 中止。
 * 不会抛异常：失败都走 onError（轮询兜底照旧，所以这里不打扰用户）。
 * 两种情况重连没有意义，报一次错就结束：401 是令牌失效；503 是服务端关了实时推送
 * （`app.notification.stream.enabled=false`），重试只会一直打服务端，等页面下次加载或
 * 后端重新打开再试——这期间 60 秒轮询照常兜底。
 */
export async function streamNotifications(
  handlers: NotificationStreamHandlers,
  options: StreamNotificationsOptions = {}
): Promise<void> {
  const {
    signal,
    fetchImpl = fetch,
    baseDelayMs = RECONNECT_BASE_MS,
  } = options;
  let lastEventId: string | null = null;
  let delay = baseDelayMs;

  while (!signal?.aborted) {
    try {
      await openNotificationStream(handlers, {
        fetchImpl,
        signal,
        lastEventId,
        onFrame: () => {
          // 收到任何一帧（含心跳）说明连接是好的，退避从头开始
          delay = baseDelayMs;
        },
        onEventId: (id) => {
          lastEventId = id;
        },
      });
    } catch (error) {
      const failure =
        error instanceof NotificationStreamError
          ? error
          : new NotificationStreamError("network", String(error));
      handlers.onError?.(failure);
      // 401：令牌失效；503：服务端关了实时推送。重连都没有意义，直接收工
      if (failure.kind === "unauthorized" || failure.kind === "disabled") return;
    }
    if (signal?.aborted) return;
    await sleep(delay, signal);
    delay = Math.min(delay * 2, RECONNECT_MAX_MS);
  }
}
