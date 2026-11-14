import axios from "axios";

export interface PendingAction {
  id: string;
  actionType: string;
  status: string;
  argsHash: string;
  stockNumber?: string;
  stockName?: string;
  side?: string;
  orderType?: string;
  quantity?: number;
  limitPrice?: number;
  referencePrice?: number;
  latestPrice?: number;
  latestPriceTime?: string;
  estimatedAmount?: number;
  targetOrderId?: number;
  errorCode?: string;
  executedPrice?: number;
  executedAmount?: number;
  createdOrderId?: number;
  createdAt: string;
  expiresAt: string;
  serverTime: string;
}
const base = "/api/v1/pending-actions";
export const listPendingActions = () =>
  axios
    .get<{ items: PendingAction[] }>(base, {
      params: { limit: 20 },
    })
    .then((r) => r.data.items);
export const getPendingAction = (id: string) =>
  axios
    .get<PendingAction>(`${base}/${encodeURIComponent(id)}`)
    .then((r) => r.data);
export const confirmPendingAction = (action: PendingAction) =>
  axios
    .post<PendingAction>(`${base}/${encodeURIComponent(action.id)}/confirm`, {
      argsHash: action.argsHash,
    })
    .then((r) => r.data);
export const rejectPendingAction = (id: string) =>
  axios
    .post<PendingAction>(`${base}/${encodeURIComponent(id)}/reject`)
    .then((r) => r.data);
