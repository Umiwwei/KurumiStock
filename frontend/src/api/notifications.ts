import axios from "axios";

// 站内通知接口（后端 /api/notifications，用户从 JWT 取，路径里没有 userId）。
// 分页规则：按 notificationId 倒序，before 是上一页最后一条的 notificationId（不包含），
// 返回条数小于 limit 表示没有更多。

export type NotificationType = "ORDER_FILLED" | "ORDER_CANCELLED";

export interface NotificationDto {
  notificationId: number;
  type: NotificationType;
  title: string;
  content: string;
  isRead: boolean;
  /** ISO-8601 带时区，例如 2026-11-09T09:30:00+08:00 */
  createTime: string;
}

export interface UnreadCount {
  count: number;
}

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
    .post<UnreadCount>("/api/notifications/read-all")
    .then((r) => r.data?.count ?? 0);
