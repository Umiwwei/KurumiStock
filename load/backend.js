// Java 后端的混合负载。用固定到达率（open model）：服务变慢时请求不会跟着变少，延迟不会被低估。
// 环境变量由 load/run.sh 传入：BASE_URL、SYMBOLS、RATE（每秒请求数）、DURATION、USERS、LOAD_PASSWORD。
import http from 'k6/http';
import { check } from 'k6';
import exec from 'k6/execution';
import { assetValuesMatch, expectedNumber } from './assets.mjs';

const BASE = __ENV.BASE_URL;
const SYMBOLS = __ENV.SYMBOLS.split(',');
const USERS = Number(__ENV.USERS || 100);
const RATE = Number(__ENV.RATE || 20);
const ASSETS_ONLY = __ENV.WORKLOAD === 'assets';
const EXPECTED_POSITION = ASSETS_ONLY ? expectedNumber('EXPECTED_POSITION_VALUE', __ENV.EXPECTED_POSITION_VALUE) : 0;
const EXPECTED_CASH = ASSETS_ONLY ? expectedNumber('EXPECTED_CASH', __ENV.EXPECTED_CASH) : 0;
const WARMUP_REQUESTS = expectedNumber('WARMUP_REQUESTS', __ENV.WARMUP_REQUESTS || '0');
if (!Number.isInteger(WARMUP_REQUESTS) || WARMUP_REQUESTS < 0 || (WARMUP_REQUESTS > 0 && !ASSETS_ONLY)) {
  throw new Error('WARMUP_REQUESTS 必须是非负整数，且只用于 assets 场景');
}
const JSON_HEADERS = { 'Content-Type': 'application/json' };

// 这个虚拟用户买入、还没卖出的持仓。只卖买过的，所以 400/409/422 都算失败：
// 随机卖的话大多会因为没有持仓被拒绝，事务直接回滚，测不到卖出的写入路径
const held = [];

export const options = {
  scenarios: {
    mixed: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: __ENV.DURATION || '5m',
      preAllocatedVUs: Math.max(20, RATE),
      maxVUs: Math.max(200, RATE * 10),
    },
  },
  setupTimeout: '120s',
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
  // 起步目标，不是已确认的 SLO
  thresholds: {
    'http_req_failed{phase:load}': ['rate<0.01'],
    'http_reqs{phase:load}': ['count>0'],
    checks: ['rate==1'],
    dropped_iterations: ['count==0'],
    'http_req_duration{name:assets}': ['p(95)<300'],
    ...(ASSETS_ONLY ? {} : {
      'http_req_duration{name:quote}': ['p(95)<300'],
      'http_req_duration{name:quote_recent}': ['p(95)<300'],
      'http_req_duration{name:positions}': ['p(95)<300'],
      'http_req_duration{name:news_page}': ['p(95)<300'],
      'http_req_duration{name:market_order}': ['p(95)<500'],
    }),
  },
};

// 登录走 bcrypt，放在 setup 里一次做完，不计入压测阶段
export function setup() {
  const accounts = [];
  for (let start = 1; start <= USERS; start += 10) {
    const batch = [];
    for (let n = start; n < start + 10 && n <= USERS; n++) {
      const email = `load_${String(n).padStart(4, '0')}@load.test`;
      batch.push(['POST', `${BASE}/login`, JSON.stringify({ email, password: __ENV.LOAD_PASSWORD }),
        { headers: JSON_HEADERS, tags: { name: 'setup_login', phase: 'setup' } }]);
    }
    for (const res of http.batch(batch)) {
      if (res.status !== 200) throw new Error(`登录失败：HTTP ${res.status}`);
      accounts.push({ token: res.json('api_token'), userId: res.json('user_id') });
    }
  }
  // 在 setup 预热，不进入 assets 延迟和 phase=load 的请求数；SQL 统计包含这部分请求。
  for (let start = 0; start < WARMUP_REQUESTS; start += 10) {
    const requests = [];
    for (let i = 0; i < Math.min(10, WARMUP_REQUESTS - start); i++) {
      const account = accounts[(start + i) % accounts.length];
      requests.push(['GET', `${BASE}/assets/${account.userId}`, null, {
        headers: { Authorization: `Bearer ${account.token}` },
        tags: { name: 'warmup_assets', phase: 'warmup' },
      }]);
    }
    for (const res of http.batch(requests)) {
      if (res.status !== 200 || !assetValuesMatch(res.body, EXPECTED_CASH, EXPECTED_POSITION)) {
        throw new Error('预热资产响应与 fixture 不一致');
      }
    }
  }
  return { accounts };
}

export default function ({ accounts }) {
  // 每 100 次迭代固定业务比例；账户与路由分别选取，避免某些账户永远只请求同一种接口。
  const iteration = exec.scenario.iterationInTest;
  const accountIndex = (Math.imul(iteration + 1, 2654435761) >>> 0) % accounts.length;
  const { token, userId } = accounts[accountIndex];
  const symbol = SYMBOLS[(iteration + Math.floor(iteration / 100)) % SYMBOLS.length];
  const auth = { Authorization: `Bearer ${token}` };
  const get = (url, name) => http.get(`${BASE}${url}`, { headers: auth, tags: { name, phase: 'load' } });
  if (ASSETS_ONLY) {
    const res = get(`/assets/${userId}`, 'assets');
    check(res, {
      'asset status 200': (r) => r.status === 200,
      'asset values match fixture': (r) => r.status === 200
        && assetValuesMatch(r.body, EXPECTED_CASH, EXPECTED_POSITION),
    });
    return;
  }
  const roll = (iteration % 100) / 100;
  let res;

  if (roll < 0.5) res = get(`/stock_data/real/${symbol}`, 'quote');
  else if (roll < 0.7) res = get(`/stock_data/real/recent/${symbol}`, 'quote_recent');
  else if (roll < 0.8) res = get(`/assets/${userId}`, 'assets');
  else if (roll < 0.9) res = get(`/api/user_positions/user/${userId}`, 'positions');
  else if (roll < 0.95) res = get('/news/page?pageNum=1&pageSize=20', 'news_page');
  else {
    const sell = held.length > 0 && iteration % 2 === 0 ? held.pop() : null;
    const order = sell
      ? { account: sell.account, symbol: sell.symbol, side: 'sell' }
      : { account: { token, userId }, symbol, side: 'buy' };
    res = http.post(`${BASE}/api/orders/market`,
      JSON.stringify({ userId: order.account.userId, symbol: order.symbol, quantity: 1, side: order.side }),
      { headers: { Authorization: `Bearer ${order.account.token}`, ...JSON_HEADERS },
        tags: { name: 'market_order', phase: 'load' } });
    if (order.side === 'buy' && res.status === 200) held.push({ account: order.account, symbol: order.symbol });
  }
  check(res, { 'status 200': (r) => r.status === 200 });
}
