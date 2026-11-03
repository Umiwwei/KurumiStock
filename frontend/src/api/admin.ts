import axios from "axios";
import type { Feedback } from "@/api/personal";

// 管理员接口（后端都有 @PreAuthorize("hasRole('ADMIN')")）

export interface ManagedUser {
  userId?: number;
  username: string;
  email: string;
  nickname?: string;
  avatarUrl?: string;
  status?: string;
  registerTime?: string;
  lastLoginTime?: string;
  /** 只在新建、改密码时提交；后端不会返回 */
  password?: string;
}

export interface UserRole {
  userId: number;
  roleId: number;
  roleName?: string;
}

export const ROLES = [
  { value: 0, label: "普通用户" },
  { value: 1, label: "管理员" },
];

export const getUsers = () =>
  axios.get<ManagedUser[]>("/api/v1/user-management").then((r) => r.data ?? []);

export const createUser = (u: ManagedUser) =>
  axios.post<ManagedUser>("/api/v1/user-management", u).then((r) => r.data);

export const updateUser = (u: ManagedUser) =>
  axios
    .put<ManagedUser>(`/api/v1/user-management/${u.userId}`, u)
    .then((r) => r.data);

export const deleteUser = (id: number) =>
  axios.delete(`/api/v1/user-management/${id}`);

export const exportUsers = () =>
  axios
    .get<Blob>("/api/v1/user-management/export", { responseType: "blob" })
    .then((r) => r.data);

export const getRoles = () =>
  axios.get<UserRole[]>("/api/v1/user-role/all").then((r) => r.data ?? []);

/** 设置角色：后端没有映射时新建，有则更新 */
export const setRole = (userId: number, roleId: number) =>
  axios.put<UserRole>(`/api/v1/user-role/user/${userId}`, null, {
    params: { roleId },
  });

export const getAllFeedback = () =>
  axios.get<Feedback[]>("/api/feedback/").then((r) => r.data ?? []);
