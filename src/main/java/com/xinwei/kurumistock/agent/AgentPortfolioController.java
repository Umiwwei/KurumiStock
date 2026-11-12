package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.Account;
import com.xinwei.kurumistock.agent.AgentModels.OpenOrderList;
import com.xinwei.kurumistock.agent.AgentModels.PositionList;
import com.xinwei.kurumistock.agent.AgentModels.TradeList;
import com.xinwei.kurumistock.agent.AgentModels.Watchlist;
import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 当前用户的资金、持仓、成交、自选。用户只从 JWT 取，接口没有 userId 参数；
 * 管理员通过这组接口也只能看到自己的数据。operationId 就是 Agent 的工具名（agent/evals/tools.yaml）。
 */
@RestController
@RequestMapping(path = AgentApi.PREFIX, produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "Agent：账户", description = "当前登录用户自己的数据")
@AgentContentSource("business")
public class AgentPortfolioController {

    private final PortfolioService portfolio;

    public AgentPortfolioController(PortfolioService portfolio) {
        this.portfolio = portfolio;
    }

    @GetMapping("/account")
    @Operation(operationId = "get_account", summary = "查询当前用户的可用资金、持仓市值和总资产")
    public Account account() {
        return portfolio.account(CurrentUser.id());
    }

    @GetMapping("/positions")
    @Operation(operationId = "get_positions",
            summary = "查询当前用户的持仓：数量、成本价、最新价、市值和浮动盈亏")
    public PositionList positions() {
        return new PositionList(portfolio.positions(CurrentUser.id()));
    }

    @GetMapping("/trades")
    @Operation(operationId = "get_trade_history", summary = "查询当前用户最近的成交记录，按时间倒序")
    public TradeList trades(
            @Parameter(description = "最多返回几条") @RequestParam(defaultValue = "20") @Min(1) @Max(100) int limit) {
        return new TradeList(portfolio.recentTrades(CurrentUser.id(), limit));
    }

    @GetMapping("/orders/open")
    @Operation(operationId = "get_open_orders", summary = "查询当前用户挂单中的限价单，按时间倒序。撤单前用它查挂单 ID")
    public OpenOrderList openOrders(
            @Parameter(description = "最多返回几条") @RequestParam(defaultValue = "20") @Min(1) @Max(100) int limit) {
        return new OpenOrderList(portfolio.openOrders(CurrentUser.id(), limit));
    }

    @GetMapping("/watchlist")
    @Operation(operationId = "get_watchlist", summary = "查询当前用户的自选股和最新价")
    public Watchlist watchlist() {
        return new Watchlist(portfolio.watchlist(CurrentUser.id()));
    }
}
