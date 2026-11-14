package com.xinwei.kurumistock.security;

import org.springframework.security.oauth2.jwt.BadJwtException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtException;

import java.util.UUID;

/**
 * /internal/** 的用户身份校验：先按委托验，不是委托再按任务令牌验（任务令牌的受众是专用的 agent-task，
 * 两种令牌互相验不过）。任务令牌多一道检查：对应的授权没有被撤销、没过期（见 {@link AgentTaskGrantService}）。
 */
final class AgentInternalJwtDecoder implements JwtDecoder {

    private final JwtDecoder delegation;
    private final JwtDecoder task;
    private final AgentTaskGrantService grants;

    AgentInternalJwtDecoder(JwtDecoder delegation, JwtDecoder task, AgentTaskGrantService grants) {
        this.delegation = delegation;
        this.task = task;
        this.grants = grants;
    }

    @Override
    public Jwt decode(String token) throws JwtException {
        try {
            return delegation.decode(token);
        } catch (JwtException notDelegation) {
            Jwt jwt = task.decode(token);
            UUID grantId;
            int userId;
            try {
                grantId = UUID.fromString(jwt.getClaimAsString("grant_id"));
                userId = Integer.parseInt(jwt.getSubject());
            } catch (IllegalArgumentException malformed) {
                throw new BadJwtException("invalid_token");
            }
            if (!grants.isActive(grantId, userId, jwt.getClaimAsString("task_id"))) {
                throw new BadJwtException("task grant inactive");
            }
            return jwt;
        }
    }
}
