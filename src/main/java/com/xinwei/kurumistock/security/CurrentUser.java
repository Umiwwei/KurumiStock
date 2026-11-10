package com.xinwei.kurumistock.security;

import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.function.Function;

/** 从当前请求的 JWT 中读取用户身份。 */
public final class CurrentUser {

    private CurrentUser() {
    }

    /** 当前用户 ID；未登录时返回 null。 */
    public static Integer idOrNull() {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth instanceof JwtAuthenticationToken jwt) {
            return Integer.valueOf(jwt.getToken().getSubject());
        }
        return null;
    }

    /** 当前请求所带 JWT 的过期时间；未登录或令牌没有 exp 时返回 null。 */
    public static Instant tokenExpiresAtOrNull() {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth instanceof JwtAuthenticationToken jwt) {
            return jwt.getToken().getExpiresAt();
        }
        return null;
    }

    public static int id() {
        Integer id = idOrNull();
        if (id == null) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        }
        return id;
    }

    public static boolean isAdmin() {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        return auth != null && auth.getAuthorities().stream()
                .anyMatch(a -> "ROLE_ADMIN".equals(a.getAuthority()));
    }

    /**
     * 按记录 ID 读写时调用：记录不存在、或不属于当前用户（管理员除外）时都返回 404，
     * 不区分两者，避免借此探测别人的记录是否存在。返回记录本身，方便调用方继续使用。
     */
    public static <T> T requireOwned(T record, Function<T, Integer> owner) {
        Integer ownerId = record == null ? null : owner.apply(record);
        if (ownerId == null || (!isAdmin() && ownerId != id())) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "记录不存在");
        }
        return record;
    }

    /** 请求里声明的 userId 必须是当前用户本人（管理员除外），否则 403。 */
    public static void checkOwner(Object claimedUserId) {
        Integer current = idOrNull();
        if (current == null || claimedUserId == null || isAdmin()) {
            return;
        }
        if (!String.valueOf(current).equals(String.valueOf(claimedUserId).trim())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "不能操作其他用户的数据");
        }
    }
}
