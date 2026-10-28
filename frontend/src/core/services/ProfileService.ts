import axios from "axios";

/** 别人可见的用户资料。完整资料（邮箱等）走 /users/{id}，只有本人和管理员能看。 */
export interface PublicProfile {
  userId: number;
  username: string;
  nickname?: string;
  avatarUrl?: string;
}

const MAX_IDS_PER_REQUEST = 200;

export async function fetchProfile(
  userId: number | string
): Promise<PublicProfile> {
  const { data } = await axios.get<PublicProfile>(`/profiles/${userId}`);
  return data;
}

/** 批量获取公开资料，例如论坛列表里的所有作者。 */
export async function fetchProfiles(
  userIds: number[]
): Promise<PublicProfile[]> {
  const ids = [...new Set(userIds.filter((id) => id != null))];
  const profiles: PublicProfile[] = [];
  for (let i = 0; i < ids.length; i += MAX_IDS_PER_REQUEST) {
    const { data } = await axios.get<PublicProfile[]>("/profiles", {
      params: { ids: ids.slice(i, i + MAX_IDS_PER_REQUEST).join(",") },
    });
    profiles.push(...data);
  }
  return profiles;
}
