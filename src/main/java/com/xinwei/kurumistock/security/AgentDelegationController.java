package com.xinwei.kurumistock.security;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.server.ResponseStatusException;

import java.util.Map;

@RestController
public class AgentDelegationController {
    public enum Purpose { chat, mcp }
    private final AgentDelegationService delegations;
    private final DelegationIssuanceLimiter limiter;

    public AgentDelegationController(AgentDelegationService delegations,
                                    @Value("${app.agent.delegation.requests-per-minute:30}") int limit) {
        this.delegations = delegations;
        this.limiter = new DelegationIssuanceLimiter(System::nanoTime, limit);
    }

    @PostMapping("/api/v1/agent/delegations")
    @Operation(operationId = "createAgentDelegation", summary = "换取十分钟以内的 Agent 委托凭据")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "OK"),
            @ApiResponse(responseCode = "429", description = "换取太频繁（too_many_requests），按 Retry-After 头等待后重试",
                    content = @Content)})
    public AgentDelegationService.Delegation create(@AuthenticationPrincipal Jwt login,
                                                    @RequestParam(defaultValue = "chat") Purpose purpose,
                                                    HttpServletResponse response) {
        if (!limiter.allow(login.getSubject())) {
            response.setHeader("Retry-After", "60");
            throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "too_many_requests");
        }
        return delegations.issue(login, purpose == Purpose.mcp);
    }

    @GetMapping("/.well-known/agent-jwks.json")
    @Operation(operationId = "getAgentDelegationKeys", summary = "Agent 委托验签公钥（不含私钥）")
    public Map<String, Object> keys() { return delegations.publicKeys(); }
}
