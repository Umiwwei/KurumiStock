import assert from 'node:assert/strict';
import test from 'node:test';
import { toolResults } from './sse.mjs';

for (const newline of ['\n', '\r\n']) {
  test(`解析工具结果，换行 ${JSON.stringify(newline)}`, () => {
    const body = [
      'event: meta', 'data: {}', '',
      'event: tool_result', 'data: {"name":"get_account","ok":true}', '',
      'event: done', 'data: {"answer":"完成"}', '', '',
    ].join(newline);
    assert.deepEqual(toolResults(body), [{ name: 'get_account', ok: true }]);
  });
}

test('普通文本和心跳不产生工具结果', () => {
  assert.deepEqual(toolResults(': ping\n\nevent: delta\ndata: {"text":"hi"}\n\n'), []);
});

test('工具失败不能被当成成功', () => {
  assert.equal(toolResults('event: tool_result\ndata: {"ok":false}\n\n')[0].ok, false);
});

test('损坏的工具结果 JSON 必须使检查失败', () => {
  assert.throws(() => toolResults('event: tool_result\ndata: {broken}\n\n'), SyntaxError);
});
