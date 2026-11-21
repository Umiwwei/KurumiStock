import axios from "axios";
import type {
  Operations,
  OkBody,
  QueryOf,
  RequireKeys,
  Schemas,
} from "./contract";

// 行情、交易、持仓、自选相关接口。请求/响应类型来自契约（docs/api/openapi.yaml 生成的
// generated/openapi.d.ts）。契约没有标 required，也没给枚举字段声明取值，
// 所以下面用 RequireKeys 重新断言前端依赖的必填字段，枚举取值在这里收窄；
// 这些缺口见 PR 描述，后端补全契约后可以去掉包装。

export type UserAsset = RequireKeys<
  Schemas["UserAsset"],
  "userId" | "accountBalance"
>;

export type Position = RequireKeys<
  Schemas["UserPosition"],
  "positionId" | "userId" | "symbol" | "quantity" | "entryPrice"
>;

/** side 在契约里只是 string，实际只有 buy / sell */
export type PendingOrder = Omit<
  RequireKeys<
    Schemas["PendingOrder"],
    | "pendingOrderId"
    | "userId"
    | "stockNumber"
    | "quantity"
    | "limitPrice"
    | "status"
  >,
  "side"
> & { side: "buy" | "sell" };

export type TradeRecord = RequireKeys<
  Schemas["TradeRecord"],
  "tradeId" | "userId" | "symbol" | "tradeType" | "quantity" | "price"
>;

export type WatchItem = RequireKeys<
  Schemas["UserPickStock"],
  "userId" | "stockNumber" | "importanceRate"
>;

/** 日线 */
export type DailyBar = RequireKeys<
  Schemas["StockDataHistory"],
  | "stockNumber"
  | "getTime"
  | "openPrice"
  | "closePrice"
  | "highestPrice"
  | "lowestPrice"
>;

/** 实时成交快照 */
export type RealTick = RequireKeys<
  Schemas["RealStock"],
  "stockNumber" | "getTime" | "newPrice"
>;

export type StockInfo = RequireKeys<
  Schemas["StockInfo"],
  "stockNumber" | "stockName"
>;

export type DetailQueryRow = RequireKeys<
  Schemas["StockDetailQuery"],
  "stockNumber" | "stockName" | "exchangePlace" | "getTime"
>;

// 契约里分页结果是 MyBatis-Plus 的 Page 整个导出（含 optimizeCountSql 等内部字段），
// 前端只用 records 和 total，所以仍然是这个窄的泛型，没有直接用 PageStockDetailQuery。
export interface PageResult<T> {
  records: T[];
  total: number;
}

/**
 * 下单请求。契约里 userId 是 int32，页面从路由参数拿到的是字符串，
 * 后端 Jackson 会把数字字符串转成整数，所以这里仍然允许 string；side 同样收窄。
 */
export type OrderRequest = RequireKeys<
  Omit<Schemas["OrderRequest"], "userId" | "side">,
  "symbol" | "quantity"
> & { userId: number | string; side: "buy" | "sell" };

// ---------- 账户 ----------

export const getAssets = (userId: string) =>
  axios.get<UserAsset>(`/assets/${userId}`).then((r) => r.data);

export const getPositions = (userId: string) =>
  axios
    .get<Position[]>(`/api/user_positions/user/${userId}`)
    .then((r) => r.data ?? []);

export const exportPositions = (userId: string) =>
  axios
    .get<Blob>(`/api/user_positions/export/${userId}`, { responseType: "blob" })
    .then((r) => r.data);

export const getPendingOrders = (userId: string) =>
  axios
    .get<PendingOrder[]>(`/api/pending-orders/user/${userId}`)
    .then((r) => r.data ?? []);

export const cancelPendingOrder = (id: number) =>
  axios.delete(`/api/pending-orders/${id}`);

/**
 * 已成交的记录。限价单的记录在成交前是 PENDING、撤单后是 CANCELLED，
 * 这两种不算成交，在「订单」里按挂单状态看
 */
export const getTrades = (userId: string) =>
  axios
    .get<TradeRecord[]>(`/api/trade-records/user/${userId}`)
    .then((r) =>
      (r.data ?? []).filter((t) => (t.status ?? "EXECUTED") === "EXECUTED")
    );

export const exportTrades = (tradeIds: number[]) =>
  axios
    .get<Blob>("/api/trade-records/export", {
      params: { tradeIds: tradeIds.join(",") },
      responseType: "blob",
    })
    .then((r) => r.data);

/** 市价单：成交价由服务端按当前行情决定 */
export const placeMarketOrder = (req: OrderRequest) =>
  axios
    .post<OkBody<Operations["handleMarketOrder"]>>("/api/orders/market", req)
    .then((r) => r.data);

/** 限价单：价格满足时由后台撮合 */
export const placeLimitOrder = (req: OrderRequest) =>
  axios
    .post<OkBody<Operations["createLimitOrder"]>>("/api/orders/limit", req)
    .then((r) => r.data);

// ---------- 自选 ----------

export const getWatchlist = (userId: string) =>
  axios
    .get<WatchItem[]>(`/api/user_pick_stock/user/${userId}`)
    .then((r) => r.data ?? []);

export const addWatch = (item: WatchItem) =>
  axios.post("/api/user_pick_stock", item);

export const updateWatch = (item: WatchItem) =>
  axios.put(`/api/user_pick_stock/${item.stockNumber}`, item);

export const removeWatch = (stockNumber: string, userId: string) =>
  axios.delete(`/api/user_pick_stock/${stockNumber}/${userId}`);

// ---------- 行情 ----------

export async function getStockInfo(code: string): Promise<StockInfo | null> {
  const { data } = await axios.get<StockInfo[]>(`/stock_data/info/${code}`);
  return data?.[0] ?? null;
}

/** 日线，按日期升序。since 不传时取全部 */
export async function getDailyBars(
  code: string,
  since?: Date
): Promise<DailyBar[]> {
  const { data } = since
    ? await axios.post<DailyBar[]>(`/stock_data/${code}`, {
        beginTime: since,
      })
    : await axios.get<DailyBar[]>(`/stock_data/${code}`);
  return [...(data ?? [])].sort(
    (a, b) => new Date(a.getTime).getTime() - new Date(b.getTime).getTime()
  );
}

/** 当天的实时快照；当天没有数据（休市）时退回最近一个交易日 */
export async function getIntraday(
  code: string
): Promise<{ ticks: RealTick[]; today: boolean }> {
  const today = await axios.get<RealTick[]>(`/stock_data/real/${code}`);
  if (today.data?.length) return { ticks: sortTicks(today.data), today: true };
  const recent = await axios.get<RealTick[]>(`/stock_data/real/recent/${code}`);
  return { ticks: sortTicks(recent.data ?? []), today: false };
}

/** 最新价：取最近一条实时快照 */
export async function getLatestPrice(code: string): Promise<number | null> {
  const { data } = await axios.get<RealTick[]>(
    `/stock_data/real/recent/${code}`
  );
  if (!data?.length) return null;
  return sortTicks(data)[data.length - 1].newPrice;
}

function sortTicks(ticks: RealTick[]): RealTick[] {
  return [...ticks].sort(
    (a, b) => new Date(a.getTime).getTime() - new Date(b.getTime).getTime()
  );
}

/** 查询参数取自契约；契约里 page、size 有默认值所以是可选的，前端要求显式传 */
export const detailQuery = (
  params: RequireKeys<
    QueryOf<Operations["getStockHistoryDetailQuery"]>,
    "page" | "size"
  >
) =>
  axios
    .get<PageResult<DetailQueryRow>>("/stock_data/history/detail_query", {
      params,
    })
    .then((r) => r.data);

// ---------- 涨跌竞猜 ----------

/** userId 同 OrderRequest 允许 string；direction 在契约里只是 string，实际只有 up / down */
export type Prediction = RequireKeys<
  Omit<Schemas["UserPredict"], "userId" | "direction">,
  "stockNumber" | "time"
> & { userId: number | string; direction: "up" | "down" };

/**
 * 昨天对这只股票的竞猜（服务端按「昨天」查，time 参数只是占位）。
 * 没有竞猜时后端返回空响应体，契约却声明一定有 UserPredict，所以这里自己带上 null。
 */
export const getYesterdayPrediction = (userId: string, stockNumber: string) =>
  axios
    .get<Prediction | null>("/users/get_predict", {
      params: { userId, stockNumber, time: new Date().toISOString() },
    })
    .then((r) => r.data || null);

/** 提交今天的竞猜，同一天重复提交会覆盖 */
export const submitPrediction = (p: Prediction) =>
  axios.post("/users/set_predict", p);

/** 交易所全称显示成简称：「深圳证券交易所」→「深交所」 */
export function exchangeLabel(place?: string): string {
  if (!place) return "";
  if (place.includes("深圳")) return "深交所";
  if (place.includes("上海")) return "上交所";
  if (place.includes("北京")) return "北交所";
  return place;
}
