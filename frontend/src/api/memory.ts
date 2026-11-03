import axios from "axios";

// 助手的长期记忆（P3）：只能看、只能改自己的

export type MemoryKind = "profile" | "fact";
export type MemoryProfileKey =
  | "market_focus"
  | "risk_preference"
  | "experience"
  | "answer_style";
export type MemorySource = "user_explicit" | "inferred";

export interface MemoryItem {
  id: number;
  kind: MemoryKind;
  profileKey?: MemoryProfileKey | null;
  content: string;
  source: MemorySource;
  createdAt: string;
  updatedAt: string;
}

export interface MemoryList {
  items: MemoryItem[];
  /** 数据库的当前时间（LocalDateTime），下一次的 updatedSince 用它，不用浏览器时钟 */
  serverTime: string;
}

export interface MemorySettings {
  enabled: boolean;
  /** 为空表示还没看过记忆说明，助手不会记任何东西 */
  noticeAcknowledgedAt?: string | null;
}

export const PROFILE_LABELS: Record<MemoryProfileKey, string> = {
  market_focus: "关注的市场或行业",
  risk_preference: "风险偏好",
  experience: "投资经验",
  answer_style: "回答风格",
};

export const SOURCE_LABELS: Record<MemorySource, string> = {
  user_explicit: "你明说的",
  inferred: "从对话推断",
};

/** 画像显示字段名，事实显示「事实」 */
export const memoryLabel = (m: MemoryItem) =>
  m.kind === "profile" && m.profileKey ? PROFILE_LABELS[m.profileKey] : "事实";

/** updatedSince 原样传回服务端给的 serverTime，不在浏览器里换算时区 */
export const listMemories = (updatedSince?: string, signal?: AbortSignal) =>
  axios
    .get<MemoryList>("/api/v1/memories", {
      params: { updatedSince: updatedSince || undefined },
      signal,
    })
    .then((r) => r.data);

export const deleteMemory = (id: number) =>
  axios.delete(`/api/v1/memories/${id}`);

export const deleteAllMemories = () => axios.delete("/api/v1/memories");

export const getMemorySettings = () =>
  axios.get<MemorySettings>("/api/v1/memories/settings").then((r) => r.data);

/** deleteAll 只能和 enabled=false 一起用 */
export const updateMemorySettings = (enabled: boolean, deleteAll = false) =>
  axios
    .put<MemorySettings>("/api/v1/memories/settings", {
      enabled,
      deleteAll: enabled ? undefined : deleteAll,
    })
    .then((r) => r.data);

export const acknowledgeMemoryNotice = () =>
  axios.post<MemorySettings>("/api/v1/memories/notice").then((r) => r.data);
