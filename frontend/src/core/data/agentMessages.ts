// 智能助手「小祥」给用户看的文案。错误提示由这里按错误码映射，不由模型生成（docs/agent/design.md「配额与降级」）。
// 错误码的来源见 agent/README.md：HTTP 错误体的 code，以及 SSE error 事件的 code。

export const AGENT_ERROR_MESSAGES: Record<string, string> = {
  unauthenticated: "登录已过期，请重新登录后再试。",
  rate_limited: "提问太频繁了，请稍等一会儿再问。",
  daily_quota_exceeded:
    "今天的智能助手额度已用完，明天再来吧。行情、交易等功能不受影响。",
  agent_unavailable:
    "智能助手暂时不可用，请稍后再试。行情、交易等功能不受影响。",
  // 全站额度用尽（和模型故障区分开），见 docs/agent/design.md「已定事项 · 月度预算」
  budget_daily_exhausted:
    "智能助手今日额度已用完，明天恢复。行情、交易等功能不受影响。",
  budget_monthly_exhausted:
    "智能助手本月额度已用完，下月 1 日恢复。行情、交易等功能不受影响。",
  model_error: "智能助手刚才出了点问题，请重新发送一次。",
  internal: "智能助手遇到内部错误，请稍后再试。",
  network: "连接智能助手失败，请检查网络后重试。",
  // 任务接口（M2）的错误码，见 agent/README.md「任务接口（M2）」
  tasks_disabled: "长任务接口暂时没有开启。",
  conversation_busy: "这个会话还有一个回答没结束，请等它完成或先取消再问。",
  task_limit_exceeded: "同时进行的回答太多了，请等当前的回答结束再问。",
  idempotency_conflict: "重复的请求被拒绝了，请重新发送一次。",
  task_not_cancellable: "这个回答已经结束，无法取消。",
  task_not_found: "找不到这个回答任务（可能已过期），请重新提问。",
  too_many_streams: "打开的问答连接太多了，请稍后再试。",
  cancelled: "已取消本次回答。",
  interrupted: "智能助手服务刚刚重启，本次回答被中断，请重新提问。",
  auth_expired: "登录已过期，请重新登录后再试。",
  task_budget_exhausted: "本次回答的额度已用完，请把问题拆小一点再问。",
  task_timeout: "本次回答超时了，请重新提问或把问题拆小一点。",
};

export const AGENT_UNKNOWN_ERROR = "智能助手暂时无法回答，请稍后再试。";

// done 事件的 stop 不是 answered 时，在回答末尾追加的说明
export const AGENT_STOP_NOTES: Record<string, string> = {
  output_limit: "（回答较长，已截断。可以把问题拆小一点再问。）",
  filtered: "（这个问题暂时无法回答。）",
};

// 任务终态不是故障、但回答没写完（取消/服务重启）时，在已生成内容末尾追加的说明
export const AGENT_TASK_END_NOTES: Record<string, string> = {
  cancelled: "（已取消本次回答，以上是已生成的内容。）",
  interrupted:
    "（智能助手服务刚刚重启，本次回答已中断。以上是已生成的内容，请重新提问。）",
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
  "你好，我是小祥。可以问我你的持仓、资金、成交记录、自选股，或者某只股票的行情和新闻。操作需要你核对卡片并确认，助手不能自行执行。";

export const agentErrorMessage = (code?: string | null): string =>
  (code && AGENT_ERROR_MESSAGES[code]) || AGENT_UNKNOWN_ERROR;

// 对话开始前给的示例问题，点一下直接发送
export const AGENT_SUGGESTIONS: string[] = [
  "我现在的持仓赚了还是亏了？",
  "帮我看看 000001 最近一个月的走势",
  "我的自选股里今天谁涨得最多？",
  "最近有哪些和银行股相关的新闻？",
];
