package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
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
     */
    @Operation(operationId = "get_my_trade_daily",
            summary = "我的每日交易统计：下单/成交/撤单笔数和成交量、成交额，默认最近 7 天")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "本人每日交易统计，按日期倒序"),
            @ApiResponse(responseCode = "401", description = "未登录")})
    @GetMapping("/trade-daily")
    public List<TradeStatDto> tradeDaily(
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to) {
        return tradeStatService.list(CurrentUser.id(), from, to);
    }
}
