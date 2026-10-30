package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.TradeOrder;
import com.xinwei.kurumistock.security.UserOwned;
import com.xinwei.kurumistock.service.SettlementService;
import com.xinwei.kurumistock.service.TradeOrderService;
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



    // 创建市价订单：按服务端最新价立即成交。没有行情 409，余额或持仓不足 422
    @PostMapping("/market")
    public String handleMarketOrder(@RequestBody OrderRequest orderRequest) {
        log.info(orderRequest.toString());
        Side orderSide = SettlementService.parseSide(orderRequest.side);
        tradeOrderService.handleMarketOrder(orderRequest.userId, orderRequest.symbol, orderRequest.quantity, orderSide);
        return "ok";
    }

    // 创建限价订单：写入挂单，由撮合任务按服务端最新价成交
    @PostMapping("/limit")
    public String createLimitOrder(@RequestBody OrderRequest orderRequest) {
        Side orderSide = SettlementService.parseSide(orderRequest.side);
        tradeOrderService.handleLimitOrder(orderRequest.userId, orderRequest.symbol, orderRequest.quantity, orderSide, orderRequest.expectedPrice);
        return "ok";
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