package com.xinwei.kurumistock.agent;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

import java.util.List;

/** 任务级授权的请求和响应（ADR 0029 第 2 条）。令牌只出现在响应里，Java 不记录令牌原文。 */
public final class AgentTaskGrantModels {

    private AgentTaskGrantModels() {
    }

    /** 任务令牌能带的 scope。propose、交易和确认永远不在其中。 */
    public enum GrantScope {
        read("agent:read"), memory("agent:memory");

        private final String authority;

        GrantScope(String authority) {
            this.authority = authority;
        }

        public String authority() {
            return authority;
        }
    }

    public record TaskGrantRequest(
            @Schema(description = "Agent 侧的任务 ID（32 位十六进制）。同一个委托只能换给同一个任务，换给别的任务返回 409")
            @NotBlank @Pattern(regexp = "^[A-Za-z0-9_-]{1,64}$") String taskId,
            @Schema(description = "任务实际需要的 scope，必须是委托 scope 的子集且包含 read；不含 propose")
            @NotEmpty @Size(min = 1, max = 2) List<@NotNull GrantScope> scopes) {
    }

    public record TaskGrant(
            @Schema(description = "授权 ID。Agent 只存这个引用，续签和撤销都凭它") String grantId,
            @Schema(description = "任务令牌（aud=agent-task，只读/记忆）。只在内存里使用，不落库、不写日志") String token,
            @Schema(description = "令牌到期时间，epoch 秒；不超过 min(30 分钟, notAfter)", format = "int64") long expiresAt,
            @Schema(description = "授权的最晚有效期，epoch 秒，等于签发委托时登录 JWT 的到期时间；续签不会延长它",
                    format = "int64") long notAfter) {
    }

    public record TaskGrantRevoked(@Schema(description = "已撤销的授权 ID") String grantId,
                                   @Schema(description = "恒为 true；授权不存在或已撤销时同样返回，撤销是幂等的") boolean revoked) {
    }
}
