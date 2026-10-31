// 智能助手「小祥」给用户看的文案。错误提示由这里按错误码映射，不由模型生成（docs/agent/design.md「配额与降级」）。
// 错误码的来源见 agent/README.md：HTTP 错误体的 code，以及 SSE error 事件的 code。

export const AGENT_ERROR_MESSAGES: Record<string, string> = {
  unauthenticated: "登录已过期，请重新登录后再试。",
  rate_limited: "提问太频繁了，请稍等一会儿再问。",
  daily_quota_exceeded: "今天的智能助手额度已用完，明天再来吧。行情、交易等功能不受影响。",
  agent_unavailable: "智能助手暂时不可用，请稍后再试。行情、交易等功能不受影响。",
  // 全站额度用尽（和模型故障区分开），见 docs/agent/design.md「已定事项 · 月度预算」
  budget_daily_exhausted: "智能助手今日额度已用完，明天恢复。行情、交易等功能不受影响。",
  budget_monthly_exhausted: "智能助手本月额度已用完，下月 1 日恢复。行情、交易等功能不受影响。",
  model_error: "智能助手刚才出了点问题，请重新发送一次。",
  internal: "智能助手遇到内部错误，请稍后再试。",
  network: "连接智能助手失败，请检查网络后重试。",
};

export const AGENT_UNKNOWN_ERROR = "智能助手暂时无法回答，请稍后再试。";

// done 事件的 stop 不是 answered 时，在回答末尾追加的说明
export const AGENT_STOP_NOTES: Record<string, string> = {
  output_limit: "（回答较长，已截断。可以把问题拆小一点再问。）",
  filtered: "（这个问题暂时无法回答。）",
};

// 调用工具时显示的进度提示，工具名见 agent/evals/tools.yaml
export const AGENT_TOOL_LABELS: Record<string, string> = {
  get_account: "查询账户资金",
  get_positions: "查询持仓",
  get_trade_history: "查询成交记录",
  get_watchlist: "查询自选股",
  search_stocks: "搜索股票",
  get_realtime_quote: "查询最新行情",
  get_daily_bars: "查询日 K 线",
  search_news: "检索新闻",
  search_forum: "检索论坛帖子",
};

export const AGENT_WELCOME =
  "你好，我是小祥。可以问我你的持仓、资金、成交记录、自选股，或者某只股票的行情和新闻。目前我只能查询，不能代你下单。";

export const agentErrorMessage = (code?: string | null): string =>
  (code && AGENT_ERROR_MESSAGES[code]) || AGENT_UNKNOWN_ERROR;
