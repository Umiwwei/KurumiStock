package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.List;

/**
 * 个人交易统计接口（ADR 0021，workflow ②）。用户只从 JWT 取，路径里没有 userId，
 * 也不提供任何跨用户查询/排行。
 */
@RestController
@RequestMapping("/api/stats/me")
public class TradeStatController {

    private final TradeStatService tradeStatService;

    public TradeStatController(TradeStatService tradeStatService) {
        this.tradeStatService = tradeStatService;
    }

    /**
     * 本人每日交易统计，按日期倒序、同一天按股票代码正序。
     * {@code from}/{@code to} 是 ISO 日期（含两端），默认最近 7 天（含今天）；只返回自己有交易记录的行。
     * <p>
     * 这是消息驱动的派生数据，<b>不是对账口径</b>（ADR 0023）：只统计统计消费组消费到的事件，
     * 统计组上线前已经过了 broker 保留期的事件、Outbox 重试次数用完没发出去的事件都不会计入，
     * 消费积压时也会比实际晚。要准确的成交明细看成交记录接口。
     */
    @Operation(operationId = "get_my_trade_daily",
            summary = "我的每日交易统计：下单/成交/撤单笔数和成交量、成交额，默认最近 7 天",
            description = "由业务事件异步累加的统计，不是对账口径：只包含统计消费者实际消费到的事件，"
                    + "统计功能上线前已过 broker 保留期的事件、发送失败被放弃的事件不计入，消费积压时数字会滞后。"
                    + "准确的成交明细以成交记录为准。")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "本人每日交易统计，按日期倒序"),
            @ApiResponse(responseCode = "401", description = "未登录", content = @Content)})
    @GetMapping("/trade-daily")
    public List<TradeStatDto> tradeDaily(
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to) {
        return tradeStatService.list(CurrentUser.id(), from, to);
    }
}
