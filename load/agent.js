// Agent 对话负载（配 load/mock_llm.py，不调用真实模型）。一半是纯文本回答，一半先调一次工具（Agent → Java）。
// k6 读完整个响应才返回，所以这里量的是整轮耗时；首字延迟看服务端指标 kurumi.agent.turn.time_to_first_delta。
// 环境变量由 load/run.sh 传入：BASE_URL、AGENT_URL、RATE（每秒轮数）、DURATION、USERS、LOAD_PASSWORD。
import http from 'k6/http';
import { check } from 'k6';
import exec from 'k6/execution';

const USERS = Number(__ENV.USERS || 100);
const RATE = Number(__ENV.RATE || 2);
const JSON_HEADERS = { 'Content-Type': 'application/json' };

export const options = {
  scenarios: {
    chat: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: __ENV.DURATION || '5m',
      preAllocatedVUs: Math.max(10, RATE * 5),
      maxVUs: Math.max(100, RATE * 50),
    },
  },
  setupTimeout: '120s',
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
  // 假模型的固定耗时：纯文本约 0.9 秒，带工具约 1.2 秒。起步目标，不是已确认的 SLO
  thresholds: {
    'http_req_failed{phase:load}': ['rate<0.01'],
    'http_reqs{phase:load}': ['count>0'],
    checks: ['rate==1'],
    dropped_iterations: ['count==0'],
    'http_req_duration{name:chat_text}': ['p(95)<2000'],
    'http_req_duration{name:chat_tool}': ['p(95)<3000'],
  },
};

export function setup() {
  const tokens = [];
  for (let start = 1; start <= USERS; start += 10) {
    const batch = [];
    for (let n = start; n < start + 10 && n <= USERS; n++) {
      const email = `load_${String(n).padStart(4, '0')}@load.test`;
      batch.push(['POST', `${__ENV.BASE_URL}/login`, JSON.stringify({ email, password: __ENV.LOAD_PASSWORD }),
        { headers: JSON_HEADERS, tags: { name: 'setup_login', phase: 'setup' } }]);
    }
    for (const res of http.batch(batch)) {
      if (res.status !== 200) throw new Error(`登录失败：HTTP ${res.status}`);
      tokens.push(res.json('api_token'));
    }
  }
  return { tokens };
}

export default function ({ tokens }) {
  const iteration = exec.scenario.iterationInTest;
  const useTool = iteration % 2 === 1;
  const accountIndex = (Math.imul(iteration + 1, 2654435761) >>> 0) % tokens.length;
  const res = http.post(`${__ENV.AGENT_URL}/v1/chat`,
    JSON.stringify({ message: useTool ? '[tool] 看看我的账户' : '你好，介绍一下你自己' }),
    {
      headers: { ...JSON_HEADERS, Authorization: `Bearer ${tokens[accountIndex]}` },
      tags: { name: useTool ? 'chat_tool' : 'chat_text', phase: 'load' },
      timeout: '120s',
    });
  let tools = [];
  let validStream = true;
  try {
    tools = String(res.body).split(/\r?\n\r?\n/)
      .filter((frame) => frame.startsWith('event: tool_result\n'))
      .map((frame) => JSON.parse(frame.slice(frame.indexOf('data: ') + 6)));
  } catch (_) {
    validStream = false;
  }
  check(res, {
    'status 200': (r) => r.status === 200,
    'stream finished with done': (r) => typeof r.body === 'string' && r.body.includes('event: done'),
    'no error event': (r) => typeof r.body === 'string' && !r.body.includes('event: error'),
    'expected tool succeeded': () => validStream && (useTool
      ? tools.length === 1 && tools[0].name === 'get_account' && tools[0].ok === true
      : tools.length === 0),
  });
}
