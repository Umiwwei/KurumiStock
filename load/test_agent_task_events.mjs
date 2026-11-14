import test from 'node:test';
import assert from 'node:assert/strict';
import { RECOVERY_NOTICE, routeTaskEvent } from '../frontend/src/core/services/agent-task-events.mjs';

// 界面对一条连接的处理：和 AgentService.streamTaskEvents / AssistantPage.vue 一致——
// snapshot 用 partialAnswer 覆盖本地文字；之后每个事件先过 routeTaskEvent，再 delta 追加、answer_reset 清空。
function show(connections) {
  let text = '';
  let notices = 0;
  for (const { snapshot, events } of connections) {
    text = snapshot.partialAnswer;
    for (const { id, type, data } of events) {
      const route = routeTaskEvent(type, id, snapshot.lastEventSeq);
      if (route === 'skip') continue;
      if (route === 'notice') {
        notices += 1;
        continue;
      }
      if (type === 'delta') text += data.text;
      else if (type === 'answer_reset') text = '';
      else if (type === 'recovered') notices += 1;
    }
  }
  return { text, notices };
}

const delta = (id, text) => ({ id, type: 'delta', data: { text } });
const recovered = (id) => ({ id, type: 'recovered', data: { count: 1, fromCheckpoint: true } });
const reset = (id) => ({ id, type: 'answer_reset', data: {} });

test('answer_reset 清空已显示的半截回答，之后的 delta 从空开始累积', () => {
  const { text, notices } = show([{
    snapshot: { partialAnswer: '', lastEventSeq: 0 },
    events: [delta(1, '重启前的半截'), recovered(2), reset(3), delta(4, '重新生成'), delta(5, '的回答')],
  }]);
  assert.equal(text, '重新生成的回答');
  assert.equal(notices, 1);
});

test('重启前已连接、重连时 answer_reset 在回放边界之前：用 snapshot，不拼接旧半截', () => {
  // 客户端已显示「旧半截」(seq<=3)；恢复完成后重连：Last-Event-ID=3，snapshot 边界 6，partialAnswer 是恢复后的新内容
  const { text } = show([
    { snapshot: { partialAnswer: '', lastEventSeq: 0 }, events: [delta(2, '旧半截'), delta(3, '回答')] },
    {
      snapshot: { partialAnswer: '新的内容', lastEventSeq: 6 },
      events: [recovered(4), reset(5), delta(6, '新的内容'), delta(7, '继续')],
    },
  ]);
  assert.equal(text, '新的内容继续');
});

test('answer_reset 在回放边界之后：先显示 snapshot 的旧内容，随后被清空再累积', () => {
  // 重连得太早：恢复还没开始，snapshot 里是重启前的半截；recovered/answer_reset 作为实时事件在边界之后到达
  const { text, notices } = show([{
    snapshot: { partialAnswer: '重启前的半截', lastEventSeq: 3 },
    events: [recovered(4), reset(5), delta(6, '重新生成'), delta(7, '完毕')],
  }]);
  assert.equal(text, '重新生成完毕');
  assert.equal(notices, 1);
});

test('恢复之后才首次打开页面：回放里的 answer_reset 和旧 delta 都被跳过，只保留 snapshot；recovered 仍提示一次', () => {
  const { text, notices } = show([{
    snapshot: { partialAnswer: '恢复后已生成的部分', lastEventSeq: 9 },
    events: [delta(1, '重启前'), recovered(2), reset(3), delta(4, '恢复后已生成'), delta(5, '的部分'), delta(10, '，继续')],
  }]);
  assert.equal(text, '恢复后已生成的部分，继续');
  assert.equal(notices, 1);
});

test('没有 seq 的事件（实时）一律分发；边界为 -1（没有 snapshot）时不跳过', () => {
  assert.equal(routeTaskEvent('delta', null, 5), 'dispatch');
  assert.equal(routeTaskEvent('answer_reset', 3, -1), 'dispatch');
  assert.equal(routeTaskEvent('answer_reset', 5, 5), 'skip');
  assert.equal(routeTaskEvent('answer_reset', 6, 5), 'dispatch');
  assert.equal(routeTaskEvent('recovered', 5, 5), 'notice');
  assert.equal(routeTaskEvent('recovered', 6, 5), 'dispatch');
});

test('恢复提示文案是中文且说明在重新生成', () => {
  assert.match(RECOVERY_NOTICE, /服务重启.*已恢复.*重新生成/);
});
