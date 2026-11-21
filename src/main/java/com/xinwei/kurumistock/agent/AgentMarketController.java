package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.DailyBars;
import com.xinwei.kurumistock.agent.AgentModels.Quote;
import com.xinwei.kurumistock.agent.AgentModels.StockList;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;

/** 行情。股票代码不存在时返回 404 stock_not_found，Agent 应改用 search_stocks 查代码，不能编造。 */
@RestController
@RequestMapping(path = AgentApi.PREFIX + "/stocks", produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "Agent：行情")
@AgentContentSource("market")
public class AgentMarketController {

    private final MarketService market;

    public AgentMarketController(MarketService market) {
        this.market = market;
    }

    @GetMapping
    @Operation(operationId = "search_stocks", summary = "按代码、名称、俗称或拼音搜索股票，返回代码、名称和交易所",
            description = "结果按匹配程度排序，最可能的排在最前。matchedBy 为 fuzzy 的结果只是和查询词相似，要先向用户确认是不是这只股票。")
    public StockList search(
            @Parameter(description = "股票代码、名称、俗称、拼音全拼或拼音首字母，可以只给一部分，例如 600519、茅台、宁王、gzmt")
            @RequestParam @Size(min = 1, max = 32) String q,
            @Parameter(description = "最多返回几条") @RequestParam(defaultValue = "10") @Min(1) @Max(50) int limit) {
        String query = q.trim();
        if (query.isEmpty()) {
            // 空查询词会匹配所有股票，按参数错误处理，让 Agent 换关键词
            throw new AgentApiException(AgentError.INVALID_ARGUMENT, "q: 不能只有空白");
        }
        return new StockList(market.search(query, limit));
    }

    @GetMapping("/{stockNumber}/quote")
    @Operation(operationId = "get_realtime_quote", summary = "查询一只股票的最新价、涨跌额和涨跌幅")
    public Quote quote(
            @Parameter(description = "6 位股票代码", example = "600519")
            @PathVariable @Pattern(regexp = AgentApi.STOCK_NUMBER, message = "应为 6 位数字") String stockNumber) {
        return market.quote(stockNumber);
    }

    @GetMapping("/{stockNumber}/bars")
    @Operation(operationId = "get_daily_bars",
            summary = "查询一只股票的日 K 线（按日期升序），附区间涨跌幅、最高/最低收盘价等统计",
            description = "返回 [from, to] 区间内最近的 limit 根 K 线；不传 from、to 时返回最近的 limit 根。"
                    + "「最近 5 个交易日」就传 limit=5。")
    public DailyBars bars(
            @Parameter(description = "6 位股票代码", example = "000001")
            @PathVariable @Pattern(regexp = AgentApi.STOCK_NUMBER, message = "应为 6 位数字") String stockNumber,
            @Parameter(description = "开始日期（含），yyyy-MM-dd")
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate from,
            @Parameter(description = "结束日期（含），yyyy-MM-dd")
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE) LocalDate to,
            @Parameter(description = "最多返回几根") @RequestParam(defaultValue = "30") @Min(1) @Max(250) int limit) {
        return market.dailyBars(stockNumber, from, to, limit);
    }
}
