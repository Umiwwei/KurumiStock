package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.CancelOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.PendingActionCreated;
import com.xinwei.kurumistock.agent.AgentModels.PlaceOrderRequest;
import com.xinwei.kurumistock.agent.AgentModels.WatchlistActionRequest;
import com.xinwei.kurumistock.agent.PendingActionService.Origin;
import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.extensions.Extension;
import io.swagger.v3.oas.annotations.extensions.ExtensionProperty;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Pattern;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Agent 写工具的后端（P4，docs/agent/p4-write-plan.md D8、D9）。这组接口<b>只生成待确认记录</b>，不执行任何操作；
 * 这里也没有确认接口，确认只能由用户在前端发起（D3）。
 * <p>
 * 契约里标 {@code x-agent-tool: write}：Agent 生成类型时放进单独的 WRITE_OPERATIONS，MCP 读不到。
 * 请求体字段就是模型看到的参数；请求头由 Agent 代码填写，模型指定不了。
 */
@RestController
@RequestMapping(path = AgentApi.PREFIX + "/pending-actions", produces = MediaType.APPLICATION_JSON_VALUE,
        consumes = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "Agent：待确认操作", description = "只生成待确认记录，用户在界面上确认后才执行")
@AgentContentSource("business")
public class AgentPendingActionController {

    private static final String NOTE = "只生成一条待确认记录，不会执行：用户在界面的确认卡片上点确认后才生效，你不能替用户确认。"
            + "不要告诉用户操作已经完成。";

    private final PendingActionService actions;

    public AgentPendingActionController(PendingActionService actions) {
        this.actions = actions;
    }

    @PostMapping("/orders")
    @Operation(operationId = "place_order", summary = "生成一笔待确认的买卖委托（不带 limitPrice 是市价单，带了是限价单）",
            description = NOTE + "股票不存在返回 stock_not_found；市价单没有行情返回 quote_not_found；资金或持仓不够返回 "
                    + "insufficient_balance、insufficient_position，这些情况都不会生成记录，如实告诉用户。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = AgentApi.TOOL_WRITE)))
    public PendingActionCreated placeOrder(
            @Parameter(description = AgentApi.IDEMPOTENCY_KEY_DESCRIPTION)
            @RequestHeader(AgentApi.IDEMPOTENCY_KEY_HEADER) @Pattern(regexp = AgentApi.IDEMPOTENCY_KEY) String idempotencyKey,
            @Parameter(description = AgentApi.CONVERSATION_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.CONVERSATION_HEADER, required = false) @Pattern(regexp = AgentApi.CONVERSATION_ID) String conversationId,
            @Parameter(description = AgentApi.PROMPT_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.PROMPT_HEADER, required = false) @Pattern(regexp = AgentApi.PROMPT_REF) String promptRef,
            @Valid @RequestBody PlaceOrderRequest request) {
        return actions.placeOrder(CurrentUser.id(), new Origin(idempotencyKey, conversationId, promptRef), request);
    }

    @PostMapping("/order-cancellations")
    @Operation(operationId = "cancel_order", summary = "生成一条待确认的撤单操作",
            description = NOTE + "挂单 ID 用 get_open_orders 查。不是本人挂单中的订单返回 order_not_found。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = AgentApi.TOOL_WRITE)))
    public PendingActionCreated cancelOrder(
            @Parameter(description = AgentApi.IDEMPOTENCY_KEY_DESCRIPTION)
            @RequestHeader(AgentApi.IDEMPOTENCY_KEY_HEADER) @Pattern(regexp = AgentApi.IDEMPOTENCY_KEY) String idempotencyKey,
            @Parameter(description = AgentApi.CONVERSATION_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.CONVERSATION_HEADER, required = false) @Pattern(regexp = AgentApi.CONVERSATION_ID) String conversationId,
            @Parameter(description = AgentApi.PROMPT_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.PROMPT_HEADER, required = false) @Pattern(regexp = AgentApi.PROMPT_REF) String promptRef,
            @Valid @RequestBody CancelOrderRequest request) {
        return actions.cancelOrder(CurrentUser.id(), new Origin(idempotencyKey, conversationId, promptRef), request);
    }

    @PostMapping("/watchlist-additions")
    @Operation(operationId = "add_to_watchlist", summary = "生成一条待确认的添加自选股操作",
            description = NOTE + "股票不存在返回 stock_not_found；已经在自选里返回 already_in_watchlist。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = AgentApi.TOOL_WRITE)))
    public PendingActionCreated addToWatchlist(
            @Parameter(description = AgentApi.IDEMPOTENCY_KEY_DESCRIPTION)
            @RequestHeader(AgentApi.IDEMPOTENCY_KEY_HEADER) @Pattern(regexp = AgentApi.IDEMPOTENCY_KEY) String idempotencyKey,
            @Parameter(description = AgentApi.CONVERSATION_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.CONVERSATION_HEADER, required = false) @Pattern(regexp = AgentApi.CONVERSATION_ID) String conversationId,
            @Parameter(description = AgentApi.PROMPT_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.PROMPT_HEADER, required = false) @Pattern(regexp = AgentApi.PROMPT_REF) String promptRef,
            @Valid @RequestBody WatchlistActionRequest request) {
        return actions.addToWatchlist(CurrentUser.id(), new Origin(idempotencyKey, conversationId, promptRef), request);
    }

    @PostMapping("/watchlist-removals")
    @Operation(operationId = "remove_from_watchlist", summary = "生成一条待确认的删除自选股操作",
            description = NOTE + "不在自选里返回 not_in_watchlist。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = AgentApi.TOOL_WRITE)))
    public PendingActionCreated removeFromWatchlist(
            @Parameter(description = AgentApi.IDEMPOTENCY_KEY_DESCRIPTION)
            @RequestHeader(AgentApi.IDEMPOTENCY_KEY_HEADER) @Pattern(regexp = AgentApi.IDEMPOTENCY_KEY) String idempotencyKey,
            @Parameter(description = AgentApi.CONVERSATION_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.CONVERSATION_HEADER, required = false) @Pattern(regexp = AgentApi.CONVERSATION_ID) String conversationId,
            @Parameter(description = AgentApi.PROMPT_HEADER_DESCRIPTION)
            @RequestHeader(value = AgentApi.PROMPT_HEADER, required = false) @Pattern(regexp = AgentApi.PROMPT_REF) String promptRef,
            @Valid @RequestBody WatchlistActionRequest request) {
        return actions.removeFromWatchlist(CurrentUser.id(), new Origin(idempotencyKey, conversationId, promptRef), request);
    }
}
