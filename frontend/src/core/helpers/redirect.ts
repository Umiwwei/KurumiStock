/**
 * 登录、注册后要跳回的地址。只接受站内路径：必须以 / 开头，
 * 不能以 // 开头，也不能含反斜杠（浏览器会把 \ 当成 /，/\evil.com 等于 //evil.com）。
 */
export function safeRedirect(target: unknown, fallback = "/dashboard"): string {
  return typeof target === "string" &&
    target.startsWith("/") &&
    !target.startsWith("//") &&
    !target.includes("\\")
    ? target
    : fallback;
}
