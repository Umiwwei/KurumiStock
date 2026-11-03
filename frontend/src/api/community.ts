import axios from "axios";
import JwtService from "@/core/services/JwtService";
import type { PageResult } from "@/api/trading";

// 论坛、好友私信相关接口

export interface ForumPost {
  postId: number;
  userId: number;
  title: string;
  content?: string;
  category?: string;
  tags?: string;
  status?: string;
  createTime?: string;
  viewCount?: number;
  commentCount?: number;
  likeCount?: number;
}

export interface ForumComment {
  commentId: number;
  postId: number;
  userId: number;
  content: string;
  createTime?: string;
  likeCount?: number;
  parentCommentId?: number;
}

export const FORUM_CATEGORIES = [
  { value: "trading", label: "交易" },
  { value: "strategy", label: "策略" },
  { value: "discussion", label: "讨论" },
];

export const categoryLabel = (c?: string) =>
  FORUM_CATEGORIES.find((x) => x.value === c)?.label ?? "未分类";

// 论坛的写接口用 token 请求头传当前用户 ID（后端 ForumPostController 约定）
const userHeader = () => ({ token: String(JwtService.getUserId() ?? "") });

export const getPosts = () =>
  axios.get<ForumPost[]>("/posts/all").then((r) => r.data ?? []);

export const getPost = (id: number | string) =>
  axios.get<ForumPost>(`/posts/${id}`).then((r) => r.data);

export const getUserPosts = (userId: string, page = 1, size = 50) =>
  axios
    .get<PageResult<ForumPost>>(`/posts/user/${userId}`, {
      params: { page, size },
    })
    .then((r) => r.data);

export const createPost = (post: Partial<ForumPost>) =>
  axios.post("/posts", post, { headers: userHeader() });

export const likePost = (id: number) =>
  axios.post(`/posts/${id}/like`, {}, { headers: userHeader() });

export const getComments = (postId: number | string) =>
  axios
    .get<ForumComment[]>(`/comments/post/${postId}`)
    .then((r) => r.data ?? []);

export const createComment = (postId: number, content: string) =>
  axios.post("/comments", { postId, content }, { headers: userHeader() });

export const likeComment = (commentId: number) =>
  axios.post(`/comments/${commentId}/like`, {}, { headers: userHeader() });

// ---------- 私信 ----------

export interface Friend {
  userId: number;
  friendId: number;
  friendNickName?: string;
  messageWindow: number;
}

export interface ChatMessage {
  id?: number;
  windowId: number;
  sender: string;
  message: string;
  sendTime: string;
}

export interface FriendRequest {
  id?: number;
  userId: number;
  friendId: number;
  checkStatue?: string;
}

export const getFriends = (userId: string) =>
  axios
    .post<Friend[]>(`/chat/get_friend_list/${userId}`)
    .then((r) => r.data ?? []);

export const getMessages = (windowId: number) =>
  axios
    .get<ChatMessage[]>(`/chat/get_window_message/${windowId}`)
    .then((r) => r.data ?? []);

export const sendMessage = (msg: ChatMessage) =>
  axios.post("/chat/add_message", msg);

export const renameFriend = (userId: string, friendId: number, name: string) =>
  axios.post("/chat/modify_nickName", {
    userId,
    friendId,
    friendNickName: name,
  });

export const deleteFriend = (userId: string, friendId: number) =>
  axios.post("/chat/delete_friend", { userId, friendId });

export const requestFriend = (userId: string, friendId: number) =>
  axios.post("/chat/add_friend", { userId, friendId });

/** 别人发给我的、还没处理的好友申请：userId 是申请人，friendId 是我 */
export const getFriendRequests = (userId: string) =>
  axios
    .get<FriendRequest[]>("/chat/get_unchecked", { params: { userId } })
    .then((r) => r.data ?? []);

export const acceptFriend = (fromUserId: number, myId: string) =>
  axios.post("/chat/ack_check", { userId: fromUserId, friendId: myId });

export const refuseFriend = (fromUserId: number, myId: string) =>
  axios.post("/chat/refuse_check", { userId: fromUserId, friendId: myId });
