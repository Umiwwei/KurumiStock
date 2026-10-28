package com.xinwei.kurumistock.security;

import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.server.ResponseStatusException;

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
