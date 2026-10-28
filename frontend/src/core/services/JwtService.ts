const ID_TOKEN_KEY = "id_token" as string;

/**
 * @description get token form localStorage
 */
export const getToken = (): string | null => {
  return window.localStorage.getItem(ID_TOKEN_KEY);
};

/**
 * @description save token into localStorage
 * @param token: string
 */
export const saveToken = (token: string): void => {
  window.localStorage.setItem(ID_TOKEN_KEY, token);
};

/**
 * @description remove token form localStorage
 */
export const destroyToken = (): void => {
  window.localStorage.removeItem(ID_TOKEN_KEY);
};

/**
 * @description 当前登录用户的 ID（登录接口返回的 user_id）；未登录时为 null
 */
export const getUserId = (): string | null => {
  try {
    const user = JSON.parse(window.localStorage.getItem("user") || "null");
    return user?.user_id != null ? String(user.user_id) : null;
  } catch {
    return null;
  }
};

export default { getToken, saveToken, destroyToken, getUserId };
