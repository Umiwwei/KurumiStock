import test from 'node:test';
import assert from 'node:assert/strict';
import { streamQuotes, isNewerQuote } from '../frontend/src/api/quote-stream.mjs';

const quote = { symbol: '000001', ts: '2026-11-13T01:00:00Z', seq: '9223372036854775806', price: 12.34, size: 1 };
const frame = `event:quotes\ndata:${JSON.stringify([quote])}\n\n`;

test('同一毫秒内仍按完整时间排序，只有时间相同时才比较大整数序号', () => {
  const previous = { ...quote, ts: '2026-11-13T01:00:00.000001Z' };
  assert.ok(isNewerQuote({ ...quote, ts: '2026-11-13T01:00:00.000002Z', seq: '1' }, previous));
  assert.equal(isNewerQuote({ ...quote, ts: '2026-11-13T01:00:00.000000999Z', seq: '9223372036854775807' }, previous), false);
  assert.equal(isNewerQuote({ ...quote, ts: '2026-11-13T01:00:00.000001000Z' }, previous), false);
  assert.ok(isNewerQuote({ ...previous, seq: '9223372036854775807' }, previous));
  assert.ok(isNewerQuote(quote, undefined));
});
function response(chunks) {
  return new Response(new ReadableStream({ start(controller) {
    for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
    controller.close();
  } }), { headers: { 'content-type': 'text/event-stream' } });
}

test('跨网络分块解析报价，保留大整数序号并忽略心跳与损坏帧', async () => {
  const abort = new AbortController();
  const received = [];
  await streamQuotes('/stream', () => 'token', (quotes) => { received.push(...quotes); abort.abort(); }, {
    signal: abort.signal,
    fetchImpl: async () => response([': ping\r\n\r', '\nevent:quotes\r\ndata:broken\r\n\r\n', frame.slice(0, 20), frame.slice(20)]),
  });
  assert.deepEqual(received, [quote]);
});

test('断线后重连使用当时令牌并恢复快照', async () => {
  const abort = new AbortController();
  const headers = [], states = [];
  let token = 'old';
  await streamQuotes('/stream', () => token, () => abort.abort(), {
    signal: abort.signal, baseDelayMs: 1, onState: (state) => states.push(state),
    fetchImpl: async (_url, options) => {
      headers.push(options.headers.Authorization);
      token = 'new';
      return response(headers.length === 1 ? [] : [frame]);
    },
  });
  assert.deepEqual(headers, ['Bearer old', 'Bearer new']);
  assert.ok(states.includes('reconnecting'));
});

test('401 拒绝后不重复连接', async () => {
  let attempts = 0;
  const states = [];
  await streamQuotes('/stream', () => null, () => assert.fail(), {
    fetchImpl: async () => { attempts++; return new Response('', { status: 401 }); },
    onState: (state) => states.push(state),
  });
  assert.equal(attempts, 1);
  assert.equal(states.at(-1), 'unauthorized');
});

test('无数据超时会中止连接，页面卸载可中止重连', async () => {
  const abort = new AbortController();
  let cancelled = false;
  await streamQuotes('/stream', () => 'token', () => assert.fail(), {
    signal: abort.signal, idleMs: 5,
    onState: (state) => { if (state === 'reconnecting') abort.abort(); },
    fetchImpl: async (_url, options) => new Promise((_resolve, reject) => {
      options.signal.addEventListener('abort', () => { cancelled = true; reject(new Error('idle')); });
    }),
  });
  assert.ok(cancelled);
});
