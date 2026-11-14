/**
 * 任务事件流里「该不该分发」的判定（纯函数，不依赖浏览器，load/test_agent_task_events.mjs 直接测它）。
 *
 * 重连时先收 snapshot（snapshot.partialAnswer 是服务端当前的权威回答，lastEventSeq 是回放边界），
 * 再收 seq > Last-Event-ID 的事件。seq <= 边界的回放事件已经体现在 snapshot 里：
 * - 普通事件（delta、answer_reset ……）跳过，否则旧的半截回答会被重复追加，或者在 answer_reset 之后又被拼回来；
 * - `recovered` 只用来提示用户（不改回答），回放里的也提示一次，这样「恢复后才首次打开/刷新页面」也看得到；
 * - 边界之后的事件（含恢复发生在 snapshot 之后的 answer_reset）照常分发。
 *
 * ADR 0029 F2：服务重启恢复任务时，服务端先发 `recovered`，再发 `answer_reset`（重启前推过的 delta 不持久，
 * 部分回答作废），随后补发一条 checkpoint 时刻的 delta，最终回答以 done.answer 为准。
 */
export const RECOVERY_NOTICE = '服务重启，任务已恢复，正在重新生成回答…';

/** @returns {'dispatch' | 'skip' | 'notice'} */
export function routeTaskEvent(event, id, snapshotSeq) {
  const replayed = id !== null && id !== undefined && snapshotSeq >= 0 && id <= snapshotSeq;
  if (!replayed) return 'dispatch';
  return event === 'recovered' ? 'notice' : 'skip';
}
