package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.TradeOrder;
import com.xinwei.kurumistock.security.UserOwned;
import com.xinwei.kurumistock.service.SettlementService;
import com.xinwei.kurumistock.service.TradeOrderService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import lombok.Data;
import lombok.ToString;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.math.BigDecimal;
import java.util.List;

@RestController
@RequestMapping("/api/orders")
@CrossOrigin(origins = "http://localhost:5173")
public class TradeOrderController {

    private static final Logger log = LoggerFactory.getLogger(TradeOrderController.class);
    @Autowired
    private TradeOrderService tradeOrderService;

    /** 成交价由服务端取（市价单）或撮合时确定（限价单），请求里不带当前价；多传的字段会被忽略。 */
    @ToString
    @Data
    @UserOwned
    public static class OrderRequest {
        Integer userId;
        String symbol;
        BigDecimal quantity;
        /** buy 或 sell */
        String side;
        /** 限价单的限价，市价单不用 */
        BigDecimal expectedPrice;
    }



    // 创建市价订单：按服务端最新价立即成交，返回成交后的订单。没有行情 409，余额或持仓不足 422
    @Operation(operationId = "handleMarketOrder", summary = "市价单：按服务端最新价立即成交，返回订单")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "已成交，返回订单（状态 executed，price 是成交价）"),
            @ApiResponse(responseCode = "409", description = "这只股票没有行情，或行情已过期，不能按市价成交"
                    + "（quote_unavailable、quote_stale）；稍后再试", content = @Content),
            @ApiResponse(responseCode = "422", description = "没有资产账户、可用资金不足或持仓不足"
                    + "（no_account、insufficient_balance、insufficient_position）；不写入任何数据", content = @Content)})
    @PostMapping("/market")
    public OrderResponse handleMarketOrder(@RequestBody OrderRequest orderRequest) {
        log.info(orderRequest.toString());
        Side orderSide = SettlementService.parseSide(orderRequest.side);
        TradeOrderService.MarketFill fill = tradeOrderService.placeMarketOrder(
                orderRequest.userId, orderRequest.symbol, orderRequest.quantity, orderSide);
        return OrderResponse.of(fill.order(), null);
    }

    // 创建限价订单：写入挂单，由撮合任务按服务端最新价成交，返回挂出的订单
    @Operation(operationId = "createLimitOrder", summary = "限价单：挂单等待撮合，返回订单")
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "已挂单，返回订单（状态 pending，pendingOrderId 用来撤单）"),
            @ApiResponse(responseCode = "422", description = "没有资产账户或可用资金不足（买单按限价冻结资金）"
                    + "（no_account、insufficient_balance）；不写入任何数据", content = @Content)})
    @PostMapping("/limit")
    public OrderResponse createLimitOrder(@RequestBody OrderRequest orderRequest) {
        Side orderSide = SettlementService.parseSide(orderRequest.side);
        TradeOrderService.LimitPlaced placed = tradeOrderService.placeLimitOrder(orderRequest.userId, orderRequest.symbol,
                orderRequest.quantity, orderSide, orderRequest.expectedPrice, null);
        return OrderResponse.of(placed.order(), placed.pendingOrderId());
    }

//    // 查询挂单
//    @GetMapping("/pending/{userId}")
//    public List<TradeOrder> getPendingOrders(@PathVariable Integer userId) {
//        return tradeOrderService.getPendingOrdersByUserId(userId);
//    }

    // 直接把订单标记为已成交，不走撮合，只给管理员用
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping("/execute/{orderId}")
    public void executeMarketOrder(@PathVariable Integer orderId) {
        tradeOrderService.executeMarketOrder(orderId);
    }

//    // 取消订单
//    @PostMapping("/cancel/{orderId}")
//    public void cancelOrder(@PathVariable Integer orderId) {
//        tradeOrderService.cancelOrder(orderId);
//    }

}