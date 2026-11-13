package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentTaskGrantModels.TaskGrant;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.TaskGrantRequest;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.TaskGrantRevoked;
import com.xinwei.kurumistock.security.AgentTaskGrantService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.extensions.Extension;
import io.swagger.v3.oas.annotations.extensions.ExtensionProperty;
import io.swagger.v3.oas.annotations.security.SecurityRequirement;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.EnumSet;
import java.util.UUID;

/**
 * Agent 任务级授权（ADR 0029 第 2 条）。这三个接口<b>不是模型工具</b>（{@code x-agent-tool: false}），
 * 只给 Agent 服务自己调用：换取要带委托，续签和撤销只凭服务令牌 + grant_id。
 */
@RestController
@RequestMapping(path = AgentApi.TASK_GRANTS_PATH, produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "Agent：任务授权", description = "Agent 服务自己调用，不是模型工具")
@AgentContentSource("system")
public class AgentTaskGrantController {

    private final AgentTaskGrantService grants;

    public AgentTaskGrantController(AgentTaskGrantService grants) {
        this.grants = grants;
    }

    @PostMapping(consumes = MediaType.APPLICATION_JSON_VALUE)
    @Operation(operationId = "create_task_grant",
            summary = "用委托换取任务级授权和第一枚任务令牌",
            description = "只接受委托（不接受登录 JWT 和任务令牌）。授权的 not_after 等于签发委托时登录 JWT 的到期时间；"
                    + "scope 限于 read、memory。对同一个委托 jti 幂等：同一任务返回同一条授权和新令牌，"
                    + "换给另一个任务或另一组 scope 返回 409 task_grant_conflict，授权已被撤销返回 409 task_grant_revoked。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = "false")))
    public TaskGrant create(@AuthenticationPrincipal Jwt delegation, @Valid @RequestBody TaskGrantRequest request) {
        return grants.exchange(delegation, request.taskId(), EnumSet.copyOf(request.scopes()));
    }

    @PostMapping("/{grantId}/renew")
    @Operation(operationId = "renew_task_grant",
            summary = "续签任务令牌",
            description = "只需要服务令牌和 grant_id。令牌有效期 min(30 分钟, not_after - now)，不延长 not_after。"
                    + "授权已撤销、已过期或不存在统一返回 401 task_grant_inactive。",
            security = @SecurityRequirement(name = "serviceToken"),
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = "false")))
    public TaskGrant renew(@PathVariable UUID grantId) {
        return grants.renew(grantId);
    }

    @DeleteMapping("/{grantId}")
    @Operation(operationId = "revoke_task_grant",
            summary = "撤销任务级授权",
            description = "幂等，授权不存在或已撤销也返回 200。撤销最迟 5 秒后对所有内部接口生效。",
            security = @SecurityRequirement(name = "serviceToken"),
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = "false")))
    public TaskGrantRevoked revoke(@PathVariable UUID grantId) {
        grants.revoke(grantId);
        return new TaskGrantRevoked(grantId.toString(), true);
    }
}
