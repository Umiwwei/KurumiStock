import axios from "axios";

// 待办、笔记、反馈、天气：个人工具类接口

// ---------- 待办（字段名沿用后端的下划线写法） ----------

export interface Todo {
  id?: number;
  title: string;
  content?: string | null;
  type?: string | null;
  limit_Time?: string | null;
  begin_Time?: string | null;
  end_Time?: string | null;
  status: "waiting" | "finished" | string;
  creator?: string;
  create_Time?: string | null;
}

export const getTodos = () =>
  axios.get<Todo[]>("/projectTodo/query").then((r) => r.data ?? []);

/** 不带 id 时后端新建，带 id 时更新（只能改自己的） */
export const saveTodo = (todo: Todo) => axios.put("/projectTodo/update", todo);

export const deleteTodo = (id: number) =>
  axios.delete(`/projectTodo/delete/${id}`);

// ---------- 笔记（后端 Article） ----------

export interface Note {
  articleId?: number;
  userId?: number;
  title: string;
  content: string;
  status?: string;
  createTime?: string;
  updateTime?: string;
}

export const getNotes = (userId: string) =>
  axios
    .get<Note[]>(`/api/v1/articles/user/${userId}`)
    .then((r) => r.data ?? []);

export const createNote = (note: Note) =>
  axios.post<Note>("/api/v1/articles", note).then((r) => r.data);

export const updateNote = (note: Note) =>
  axios
    .put<Note>(`/api/v1/articles/${note.articleId}`, note)
    .then((r) => r.data);

export const deleteNote = (id: number) =>
  axios.delete(`/api/v1/articles/${id}`);

// ---------- 反馈 ----------

export interface Feedback {
  feedbackId?: number;
  userId?: number | string;
  type: "survey" | "complaint" | string;
  content: string;
  createTime?: string;
}

export const FEEDBACK_TYPES = [
  { value: "survey", label: "建议反馈" },
  { value: "complaint", label: "投诉" },
];

export const feedbackTypeLabel = (t?: string) =>
  FEEDBACK_TYPES.find((x) => x.value === t)?.label ?? t ?? "";

export const getMyFeedback = (userId: string) =>
  axios
    .get<Feedback[]>(`/api/feedback/user/${userId}`)
    .then((r) => r.data ?? []);

export const submitFeedback = (fb: Feedback) =>
  axios.post("/api/feedback/", fb);

export const updateFeedback = (fb: Feedback) =>
  axios.put(`/api/feedback/${fb.feedbackId}`, fb);

export const deleteFeedback = (id: number) =>
  axios.delete(`/api/feedback/${id}`);

// ---------- 天气 ----------

export interface Weather {
  id: number;
  cityName: string;
  date: string;
  weatherType?: string;
  temperatureHigh?: string;
  temperatureLow?: string;
  humidity?: string;
  windDirection?: string;
  windLevel?: string;
  airQuality?: string;
  aqi?: number;
  pm25?: number;
  sunrise?: string;
  sunset?: string;
  notice?: string;
}

export const queryWeather = (city?: string, date?: string) =>
  axios
    .get<Weather[]>("/weather/query", {
      params: { city: city || undefined, date: date || undefined },
    })
    .then((r) => r.data ?? []);

/** 删除一条记录（管理员），返回按同样条件重新查询的结果 */
export const deleteWeather = (id: number, city?: string, date?: string) =>
  axios
    .delete<Weather[]>(`/weather/delete/${id}`, {
      params: { city: city || undefined, date: date || undefined },
    })
    .then((r) => r.data ?? []);
