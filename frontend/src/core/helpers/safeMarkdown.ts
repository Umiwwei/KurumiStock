import { Marked } from "marked";

// 渲染不可信的 Markdown（智能助手的回答：模型可能复述新闻、论坛帖子里的内容）。
// - 原始 HTML 一律当文字显示（先转义 & < > " '）；
// - 链接只放行 http、https、mailto 和站内相对路径，其他协议（javascript:、data: 等）只显示文字；
// - 不加载图片：图片语法只显示替代文字，避免向第三方地址发请求泄露 IP 和 Referer。

const escapeHtml = (text: string): string =>
  text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

const SAFE_URL = /^(https?:|mailto:|\/(?!\/)|#)/i;

export const isSafeUrl = (href: string | null | undefined): boolean => {
  if (!href) return false;
  // 去掉控制字符和空白后再判断，防止 "java\tscript:" 之类的绕过
  // eslint-disable-next-line no-control-regex
  const normalized = href.replace(/[\u0000- \u007f]/g, "");
  return SAFE_URL.test(normalized);
};

const marked = new Marked({
  breaks: true,
  gfm: true,
  renderer: {
    html({ text }) {
      return escapeHtml(text);
    },
    link({ href, title, tokens }) {
      const label = this.parser.parseInline(tokens);
      if (!isSafeUrl(href)) return label;
      const titleAttr = title ? ` title="${escapeHtml(title)}"` : "";
      return `<a href="${escapeHtml(
        href
      )}"${titleAttr} target="_blank" rel="noopener noreferrer nofollow">${label}</a>`;
    },
    image({ text }) {
      return escapeHtml(text || "");
    },
  },
});

export const renderSafeMarkdown = (text: string): string =>
  marked.parse(text, { async: false }) as string;
