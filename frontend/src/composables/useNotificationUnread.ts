import { onBeforeUnmount, onMounted, readonly, ref } from "vue";
import { unreadCount as fetchUnreadCount } from "@/api/notifications";
import JwtService from "@/core/services/JwtService";

// 通知未读数：顶栏角标和通知中心页面共用同一份模块级状态。
// 每 60 秒拉一次；未登录或接口失败时静默处理（角标按 0 显示），不弹错误提示。
// 页面标记已读后调用 refresh()，角标立刻更新，不用等下一轮轮询。

const POLL_MS = 60_000;

const count = ref(0);
/** 多个组件同时用这个状态，最后一个卸载时停掉轮询 */
let consumers = 0;
let timer: number | undefined;
/** 只接受最新一次请求的结果，避免慢请求把新数字覆盖回旧值 */
let requestSeq = 0;

async function refresh(): Promise<void> {
  // 即使未登录也要递增序号：登出瞬间还在飞的请求返回后，不能把旧账号的未读数写回角标
  const seq = ++requestSeq;
  if (!JwtService.getToken()) {
    count.value = 0;
    return;
  }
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
    // 每次挂载都立即取一次：新页面打开时角标是新的
    void refresh();
  });

  onBeforeUnmount(() => {
    consumers -= 1;
    if (consumers <= 0) {
      consumers = 0;
      stopPolling();
    }
  });

  return { unread: readonly(count), refresh };
}
