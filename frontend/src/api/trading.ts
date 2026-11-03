import axios from "axios";

// 行情、交易、持仓、自选相关接口。字段和后端 model 一一对应（见 docs/api/openapi.yaml）。

export interface UserAsset {
  userId: number;
  accountBalance: number;
  positionValue?: number;
  totalAssets?: number;
  updateTime?: string;
}

export interface Position {
  positionId: number;
  userId: number;
  symbol: string;
  quantity: number;
  entryPrice: number;
  entryTime?: string;
  status?: string;
}

export interface PendingOrder {
  pendingOrderId: number;
  userId: number;
  stockNumber: string;
  side: "buy" | "sell";
  quantity: number;
  limitPrice: number;
  status: string;
  createTime?: string;
}

export interface TradeRecord {
  tradeId: number;
  userId: number;
  symbol: string;
  tradeType: string;
  orderType?: string;
  quantity: number;
  price: number;
  totalValue?: number;
  status?: string;
  tradeTime?: string;
  remarks?: string;
}

export interface WatchItem {
  userId: number;
  stockNumber: string;
  importanceRate: number;
  pickTime?: string;
}

/** 日线 */
export interface DailyBar {
  stockNumber: string;
  getTime: string;
  openPrice: number;
  closePrice: number;
  highestPrice: number;
  lowestPrice: number;
  priceChange?: number;
  amplitude?: number;
  turnover?: number;
  turnoverRate?: number;
}

/** 实时成交快照 */
export interface RealTick {
  stockNumber: string;
  getTime: string;
  newPrice: number;
  buyVol?: number;
  sellVol?: number;
  turnoverRate?: number;
}

export interface StockInfo {
  stockNumber: string;
  stockName: string;
  exchangePlace?: string;
}

export interface DetailQueryRow {
  stockNumber: string;
  stockName: string;
  exchangePlace: string;
  getTime: string;
  openPrice?: number;
  closePrice?: number;
  realPrice?: number;
}

export interface PageResult<T> {
  records: T[];
  total: number;
}

export interface OrderRequest {
  userId: number | string;
  symbol: string;
  side: "buy" | "sell";
  quantity: number;
  expectedPrice?: number;
}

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
  axios.post<string>("/api/orders/market", req).then((r) => r.data);

/** 限价单：价格满足时由后台撮合 */
export const placeLimitOrder = (req: OrderRequest) =>
  axios.post<string>("/api/orders/limit", req).then((r) => r.data);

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

export const detailQuery = (params: {
  page: number;
  size: number;
  stockNumber?: string;
  stockName?: string;
  exchangePlace?: string;
  beginTime?: string;
  endTime?: string;
}) =>
  axios
    .get<PageResult<DetailQueryRow>>("/stock_data/history/detail_query", {
      params,
    })
    .then((r) => r.data);

// ---------- 涨跌竞猜 ----------

export interface Prediction {
  userId: number | string;
  stockNumber: string;
  time: string;
  direction: "up" | "down";
}

/** 昨天对这只股票的竞猜（服务端按「昨天」查，time 参数只是占位） */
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
