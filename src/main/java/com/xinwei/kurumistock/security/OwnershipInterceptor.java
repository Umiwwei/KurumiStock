package com.xinwei.kurumistock.security;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.HandlerMapping;

import java.util.Map;

/**
 * 旧接口通过路径变量、查询参数或 token 请求头传 userId。这里统一要求它等于当前用户（管理员除外），
 * 防止改一下 URL 就能读写别人的数据。
 */
public class OwnershipInterceptor implements HandlerInterceptor {

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        @SuppressWarnings("unchecked")
        Map<String, String> pathVars = (Map<String, String>) request.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE);
        if (pathVars != null) {
            CurrentUser.checkOwner(pathVars.get("userId"));
        }
        CurrentUser.checkOwner(request.getParameter("userId"));
        CurrentUser.checkOwner(request.getHeader("token"));
        return true;
    }
}
