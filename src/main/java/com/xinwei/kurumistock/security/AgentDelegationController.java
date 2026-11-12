package com.xinwei.kurumistock.security;

import io.swagger.v3.oas.annotations.Operation;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.bind.annotation.RequestParam;

import java.util.Map;

@RestController
public class AgentDelegationController {
    public enum Purpose { chat, mcp }
    private final AgentDelegationService delegations;

    public AgentDelegationController(AgentDelegationService delegations) { this.delegations = delegations; }

    @PostMapping("/api/v1/agent/delegations")
    @Operation(operationId = "createAgentDelegation", summary = "换取十分钟以内的 Agent 委托凭据")
    public AgentDelegationService.Delegation create(@AuthenticationPrincipal Jwt login,
                                                    @RequestParam(defaultValue = "chat") Purpose purpose) {
        return delegations.issue(login, purpose == Purpose.mcp);
    }

    @GetMapping("/.well-known/agent-jwks.json")
    @Operation(operationId = "getAgentDelegationKeys", summary = "Agent 委托验签公钥（不含私钥）")
    public Map<String, Object> keys() { return delegations.publicKeys(); }
}
