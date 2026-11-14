package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.ConfirmPendingActionRequest;
import com.xinwei.kurumistock.agent.AgentModels.PendingActionList;
import com.xinwei.kurumistock.agent.AgentModels.PendingActionView;
import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Pattern;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

/**
 * 前端的确认卡片（P4，docs/agent/p4-write-plan.md D3、D14）。<b>这是唯一能确认待确认记录的入口</b>：
 * 用户在界面上点确认，前端带用户 JWT 直接调这里，不经过 Agent。模型工具、内部接口、MCP 都没有确认能力。
 * <p>
 * 只能看和操作自己的记录，管理员也一样。不存在和不是自己的都返回 404。放在 agent 包，错误格式和内部接口一样是 Problem Details。
 */
@RestController
@RequestMapping(path = "/api/v1/pending-actions", produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "待确认操作", description = "助手生成的操作，用户确认后才执行")
public class PendingActionController {

    private final PendingActionConfirmService actions;

    public PendingActionController(PendingActionConfirmService actions) {
        this.actions = actions;
    }

    @GetMapping
    @Operation(operationId = "listPendingActions", summary = "我的待确认操作，最新的在前",
            description = "status=pending 只返回还没过期的，刷新页面后用它恢复确认卡片")
    public PendingActionList list(
            HttpServletRequest http,
            @Parameter(description = "只返回这个状态的；不传返回全部")
            @RequestParam(required = false)
            @Pattern(regexp = "^(pending|executed|rejected|expired|price_changed|failed)$") String status,
            @Parameter(description = "最多返回几条") @RequestParam(defaultValue = "20") @Min(1) @Max(50) int limit) {
        rejectServiceCalls(http);
        return actions.list(CurrentUser.id(), status, limit);
    }

    @GetMapping("/{id}")
    @Operation(operationId = "getPendingAction", summary = "一条待确认操作，确认卡片的内容都从这里取")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "OK"),
            @ApiResponse(responseCode = "404", description = "没有这条待确认操作，或不是自己的（pending_action_not_found）",
                    content = @Content)})
    public PendingActionView get(@PathVariable UUID id, HttpServletRequest http) {
        rejectServiceCalls(http);
        return actions.get(CurrentUser.id(), id);
    }

    @PostMapping(path = "/{id}/confirm", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "OK"),
            @ApiResponse(responseCode = "404", description = "没有这条待确认操作，或不是自己的（pending_action_not_found）",
                    content = @Content),
            @ApiResponse(responseCode = "409", description = "已处理、已过期或 argsHash 不符"
                    + "（pending_action_not_pending、pending_action_expired、args_hash_mismatch）", content = @Content),
            @ApiResponse(responseCode = "503", description = "助手的写操作已关闭（agent_writes_disabled）", content = @Content)})
    @Operation(operationId = "confirmPendingAction", summary = "确认并执行",
            description = "只能成功一次。执行结果看响应的 status：executed 已执行；price_changed 市价偏差超过 1% 已作废；"
                    + "failed 执行不了，原因在 errorCode。这三种都返回 200，都要用户重新发起才能再试。"
                    + "已处理 409 pending_action_not_pending；已过期 409 pending_action_expired；"
                    + "argsHash 不符 409 args_hash_mismatch；写操作关闭时 503 agent_writes_disabled。")
    public PendingActionView confirm(@PathVariable UUID id, @Valid @RequestBody ConfirmPendingActionRequest request,
                                     HttpServletRequest http) {
        rejectServiceCalls(http);
        return actions.confirm(CurrentUser.id(), id, request.argsHash());
    }

    @PostMapping("/{id}/reject")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "OK"),
            @ApiResponse(responseCode = "404", description = "没有这条待确认操作，或不是自己的（pending_action_not_found）",
                    content = @Content),
            @ApiResponse(responseCode = "409", description = "已经执行、作废或过期"
                    + "（pending_action_not_pending、pending_action_expired）", content = @Content)})
    @Operation(operationId = "rejectPendingAction", summary = "拒绝",
            description = "重复拒绝返回 200；已经执行、作废或过期的返回 409。写操作关闭时也能拒绝。")
    public PendingActionView reject(@PathVariable UUID id, HttpServletRequest http) {
        rejectServiceCalls(http);
        return actions.reject(CurrentUser.id(), id);
    }

    /** 纵深防御：委托 JWT 本身就不能通过普通安全链；服务令牌误带到卡片接口也明确拒绝。 */
    private static void rejectServiceCalls(HttpServletRequest http) {
        if (http.getHeader(AgentApi.SERVICE_TOKEN_HEADER) != null) {
            throw new AgentApiException(AgentError.FORBIDDEN, "这组接口只给前端用");
        }
    }
}
