import { onBeforeUnmount, onMounted, readonly, ref } from "vue";
import {
  streamNotifications,
  unreadCount as fetchUnreadCount,
  type NotificationDto,
} from "@/api/notifications";
import JwtService from "@/core/services/JwtService";

// 通知未读数：顶栏角标和通知中心页面共用同一份模块级状态。
// 实时推送（ADR 0023）：页面挂载时开一条 SSE 长连接，收到推送立刻重拉未读数并通知页面；
// 60 秒轮询保留，作为断线、推送关闭（503）时的兜底。
// 未登录或接口失败时静默处理（角标按 0 显示），不弹错误提示。
// 页面标记已读后调用 refresh()，角标立刻更新，不用等下一轮轮询。

const POLL_MS = 60_000;

type NotificationListener = (notification: NotificationDto) => void;

const count = ref(0);
/** 多个组件同时用这个状态，最后一个卸载时停掉轮询和长连接 */
let consumers = 0;
let timer: number | undefined;
/** 只接受最新一次请求的结果，避免慢请求把新数字覆盖回旧值 */
let requestSeq = 0;
/** SSE 的取消句柄；没有连接时为 undefined */
let streamAbort: AbortController | undefined;
/**
 * 被服务端以 401 拒掉的那个令牌。401 之后长连接不再自己重连（拿同一个令牌重试没有意义），
 * 但令牌换了（重新登录、续期）就该重新连上，否则要等页面刷新才恢复实时推送。
 */
let rejectedToken: string | null = null;
/** 实时推送的订阅者；全页面共用一条长连接，不按订阅者各开一条 */
const listeners = new Set<NotificationListener>();

/**
 * 订阅实时推送，返回取消订阅函数。
 * 长连接由 useNotificationUnread() 按引用计数开/关，订阅者不需要自己连。
 */
export function onNotificationPushed(
  listener: NotificationListener
): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function handlePushed(notification: NotificationDto) {
  // 推送只当「有新通知」的信号，未读数重新拉一次，不在本地 +1：通知在事务提交后才推，
  // 提交和推送之间返回的轮询结果已经数过这一条，再 +1 就会多算。refresh() 递增请求序号，
  // 也让推送前发出、还在飞的轮询结果作废
  void refresh();
  for (const listener of [...listeners]) {
    try {
      listener(notification);
    } catch {
      // 一个页面回调出错不能影响别的订阅者，更不能把长连接带崩
    }
  }
}

function startStream() {
  const token = JwtService.getToken();
  if (streamAbort || !token || token === rejectedToken) return;
  const controller = new AbortController();
  streamAbort = controller;
  void streamNotifications(
    {
      onNotification: handlePushed,
      onError: (error) => {
        // 记下被拒的令牌：refresh() 发现令牌换了再重连
        if (error.kind === "unauthorized") rejectedToken = token;
        // 推送不可用不影响功能（轮询兜底），只在开发时留个日志方便排查
        if (import.meta.env.DEV) {
          console.debug(
            "[notifications] 实时推送断开：",
            error.kind,
            error.message
          );
        }
      },
    },
    { signal: controller.signal }
  ).finally(() => {
    if (streamAbort === controller) streamAbort = undefined;
  });
}

function stopStream() {
  const controller = streamAbort;
  streamAbort = undefined;
  controller?.abort();
}

async function refresh(): Promise<void> {
  // 即使未登录也要递增序号：登出瞬间还在飞的请求返回后，不能把旧账号的未读数写回角标
  const seq = ++requestSeq;
  if (!JwtService.getToken()) {
    count.value = 0;
    return;
  }
  // 长连接因为 401 停了、而现在令牌已经换了：顺着轮询把它重新连上。
  // 只看令牌变没变，不看 503（服务端关了推送）——那种情况重连只会一直打服务端
  if (consumers > 0 && rejectedToken !== null) startStream();
  try {
    const value = await fetchUnreadCount();
    if (seq === requestSeq) count.value = value;
  } catch {
    // 网络异常、服务不可用时先按 0 显示，等下一轮轮询再试
    if (seq === requestSeq) count.value = 0;
  }
}

function startPolling() {
  if (timer !== undefined) return;
  timer = window.setInterval(() => {
    // 页面在后台时不用白白请求，回到前台后下一轮会刷新
    if (!document.hidden) void refresh();
  }, POLL_MS);
}

function stopPolling() {
  if (timer === undefined) return;
  window.clearInterval(timer);
  timer = undefined;
}

export function useNotificationUnread() {
  onMounted(() => {
    consumers += 1;
    startPolling();
    startStream();
    // 每次挂载都立即取一次：新页面打开时角标是新的
    void refresh();
  });

  onBeforeUnmount(() => {
    consumers -= 1;
    if (consumers <= 0) {
      consumers = 0;
      stopPolling();
      stopStream();
    }
  });

  return { unread: readonly(count), refresh };
}
