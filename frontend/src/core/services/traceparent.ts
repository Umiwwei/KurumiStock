// 请求关联（ADR 0020）：每个请求一个 W3C traceparent，后端和 Agent 用它把日志串起来。
// 用 getRandomValues：randomUUID 只在 HTTPS 下可用
const randomHex = (bytes: number): string =>
  Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (byte) =>
    byte.toString(16).padStart(2, "0")
  ).join("");

export const TRACEPARENT_HEADER = "traceparent";

export const newTraceparent = (): string =>
  `00-${randomHex(16)}-${randomHex(8)}-01`;
