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

/** 只显示日期部分：「2026-10-30」 */
export function formatDate(value?: string | null): string {
  if (!value) return "";
  return value.replace("T", " ").slice(0, 10);
}

/**
 * 带时区的时间（java.util.Date 序列化成 UTC）按本地时区取日期，YYYY-MM-DD。
 * LocalDateTime 这类不带时区的字符串用 formatDate 直接截取即可。
 */
export function formatLocalDate(value?: string | null): string {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? value.slice(0, 10)
    : d.toLocaleDateString("en-CA");
}

/** 数字按千分位显示，默认两位小数；空值显示「—」 */
export function formatNumber(
  value?: number | string | null,
  digits = 2
): string {
  if (value == null || value === "") return "—";
  const n = Number(value);
  if (Number.isNaN(n)) return "—";
  return n.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** 金额：¥ + 千分位两位小数 */
export function formatMoney(value?: number | string | null): string {
  const text = formatNumber(value, 2);
  return text === "—" ? text : `¥${text}`;
}

/** 「3 分钟前」「昨天」这类相对时间，超过一周显示日期 */
export function formatRelative(value?: string | null): string {
  if (!value) return "";
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return formatDateTime(value);
  const diff = Date.now() - t;
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (diff < minute) return "刚刚";
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前`;
  if (diff < day) return `${Math.floor(diff / hour)} 小时前`;
  if (diff < 2 * day) return "昨天";
  if (diff < 7 * day) return `${Math.floor(diff / day)} 天前`;
  return formatDate(value);
}
