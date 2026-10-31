/** 后端 LocalDateTime（如 2026-10-30T15:00:00）显示成「2026-10-30 15:00」 */
export function formatDateTime(value?: string | null): string {
  if (!value) return "";
  return value.replace("T", " ").slice(0, 16);
}

/**
 * 外部来源（RSS 摘要等）可能带 HTML，只取纯文本显示，不能用 v-html 直接渲染。
 * DOMParser 解析出的文档不会执行脚本，也不会加载图片等资源。
 */
export function htmlToText(html?: string | null): string {
  if (!html) return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  doc.querySelectorAll("script, style, noscript").forEach((el) => el.remove());
  return (doc.body.textContent || "").replace(/\s+/g, " ").trim();
}

/**
 * 外部链接（RSS 文章链接、RSS 源地址）只放行 http / https，
 * javascript:、data: 等其他协议一律当作没有链接，避免绑到 href 上被执行。
 */
export function safeExternalUrl(url?: string | null): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:"
      ? parsed.href
      : undefined;
  } catch {
    return undefined;
  }
}
