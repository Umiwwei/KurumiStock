import JwtService from "@/core/services/JwtService";

// 智能助手服务（agent/），接口说明见 agent/README.md「对话接口」。
// 用户身份只靠登录拿到的 JWT（Authorization 头），请求体里不带 userId。
const AGENT_API_URL: string =
  import.meta.env.VITE_AGENT_API_URL || "http://localhost:8000";

export interface AgentToolCall {
  name: string;
  args: Record<string, unknown>;
  ok: boolean;
  error: string | null;
}

export interface AgentDone {
  answer: string;
  stop: "answered" | "output_limit" | "filtered";
  usage: { inputTokens: number; outputTokens: number; cachedTokens: number };
  toolCalls: AgentToolCall[];
}

export interface AgentHandlers {
  onMeta?: (data: { conversationId: string; prompt: string }) => void;
  onDelta?: (text: string) => void;
  onToolCall?: (data: { name: string; args: Record<string, unknown> }) => void;
  onToolResult?: (data: { name: string; ok: boolean; error: string | null }) => void;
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

/** 解析一个 SSE 块（以空行分隔），返回事件名和 data。 */
const parseBlock = (block: string): { event: string; data: any } | null => {
  let event = "";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (!event) return null;
  try {
    return { event, data: data.length ? JSON.parse(data.join("\n")) : {} };
  } catch {
    return null;
  }
};

/**
 * 发一条消息，按 SSE 事件回调。最后一定会调用 onDone 或 onError 之一（被 signal 取消时除外）。
 * EventSource 不支持 POST 和自定义请求头，所以用 fetch 读流。
 */
export async function streamChat(
  message: string,
  conversationId: string | null,
  handlers: AgentHandlers,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${AGENT_API_URL}/v1/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${JwtService.getToken() ?? ""}`,
      },
      body: JSON.stringify(conversationId ? { message, conversationId } : { message }),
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
        if (parsed && dispatch(parsed.event, parsed.data, handlers)) finished = true;
      }
      // 流结束时最后一块可能没有以空行结尾
      if (final && !finished && buffer.trim()) {
        const parsed = parseBlock(buffer);
        buffer = "";
        if (parsed && dispatch(parsed.event, parsed.data, handlers)) finished = true;
      }
    };
    while (!finished) {
      const { value, done } = await reader.read();
      // 先拼接再统一换行符：\r\n 可能被切在两个分块之间
      buffer = (buffer + (done ? decoder.decode() : decoder.decode(value, { stream: true }))).replace(/\r\n/g, "\n");
      drain(done);
      if (done) break;
    }
  } catch {
    if (signal?.aborted) return;
  } finally {
    // 收到 done 后不再等服务端关连接
    reader?.cancel().catch(() => undefined);
  }
  if (!finished && !signal?.aborted) handlers.onError?.("network");
}
