package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.TradeOrder;
import com.xinwei.kurumistock.security.UserOwned;
import com.xinwei.kurumistock.service.TradeOrderService;
import lombok.Data;
import lombok.ToString;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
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

    @ToString
    @Data
    @UserOwned
    public static class OrderRequest {
        Integer userId;
        String symbol;
        BigDecimal quantity;
        String side;
        BigDecimal currentPrice;
        BigDecimal expectedPrice;
    }



    // 创建市场订单
    @PostMapping("/market")
    public String handleMarketOrder(@RequestBody OrderRequest orderRequest) {
        log.info(orderRequest.toString());
        Side orderSide = orderRequest.side.equalsIgnoreCase("buy") ? Side.BUY : Side.SELL;
        // Service handle this order execution and pending
        tradeOrderService.handleMarketOrder(orderRequest.userId, orderRequest.symbol, orderRequest.quantity, orderSide, orderRequest.currentPrice);
        return "ok";
    }

    // 创建限价订单
    @PostMapping("/limit")
    public String createLimitOrder(@RequestBody OrderRequest orderRequest) {
        Side orderSide = orderRequest.side.equalsIgnoreCase("buy") ? Side.BUY : Side.SELL;
        tradeOrderService.handleLimitOrder(orderRequest.userId, orderRequest.symbol, orderRequest.quantity, orderSide, orderRequest.currentPrice, orderRequest.expectedPrice);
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
//
//    // 定时执行挂单
//    // 每 10 秒执行一次
//    @Scheduled(fixedRate = 10000)
//    public void executePendingOrders() {
//        tradeOrderService.executePendingOrders();
//    }

}