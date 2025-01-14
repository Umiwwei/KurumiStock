package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.PendingOrderMapper;
import com.xinwei.kurumistock.mapper.TradeOrderMapper;
import com.xinwei.kurumistock.mapper.TradeRecordMapper;
import com.xinwei.kurumistock.model.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Date;
import java.util.List;

@Service
public class TradeOrderService {

    @Autowired
    private TradeOrderMapper tradeOrderMapper;

    @Autowired
    private StockDataBaseService stockDataBaseService;

    @Autowired
    private UserPositionService userPositionService;

    @Autowired
    private TradeRecordMapper tradeRecordMapper;

    @Autowired
    private TradeRecordService tradeRecordService;

    @Autowired
    private PendingOrderMapper pendingOrderMapper;

    @Autowired
    private AssetService assetService;

    public void handleMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal currentPrice) {
        TradeOrder order = createMarketOrder(userId, symbol, quantity, side, currentPrice);
        Integer orderId = tradeOrderMapper.insert(order);
        executeMarketOrder(orderId);

        // 创建交易记录
        TradeRecord tradeRecord = new TradeRecord();
        tradeRecord.setUserId(userId);
        tradeRecord.setSymbol(symbol);
        tradeRecord.setQuantity(quantity);
        tradeRecord.setPrice(currentPrice);
        tradeRecord.setTotalValue(currentPrice.multiply(quantity));
        tradeRecord.setTradeType(side == Side.BUY ? "buy" : "sell");
        tradeRecord.setOrderType("market");

        // 将 LocalDateTime 转换为 Date
        LocalDateTime now = LocalDateTime.now();
        tradeRecord.setTradeTime(Date.from(now.atZone(ZoneId.systemDefault()).toInstant()));

        tradeRecord.setStatus("EXECUTED");

        tradeRecordService.createTradeRecord(tradeRecord);
        int tradeId = tradeRecordMapper.insertTradeRecord(tradeRecord);

        // 只有在买入时才添加到持仓管理中
        if (side == Side.BUY) {
            UserPosition position = new UserPosition(null, userId, symbol, quantity, currentPrice, LocalDateTime.now(), "open");
            userPositionService.addPosition(position);
        } else {
            // 卖出时减少持仓数量
            userPositionService.updatePositionForSell(userId, symbol, quantity);
        }

        // 更新用户余额和总资产
        UserAsset userAsset = assetService.getAssetByUserId(userId);
        if (side == Side.BUY) {
            // 买入股票，减少余额
            userAsset.setAccountBalance(userAsset.getAccountBalance().subtract(currentPrice.multiply(quantity)));
        } else {
            // 卖出股票，增加余额
            userAsset.setAccountBalance(userAsset.getAccountBalance().add(currentPrice.multiply(quantity)));
        }
        // 更新总资产
        userAsset.setTotalAssets(userAsset.getAccountBalance().add(userAsset.getPositionValue()));
        assetService.updateAsset(userAsset);
    }

    public void handleLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal currentPrice, BigDecimal price) {
        TradeOrder order = createLimitOrder(userId, symbol, quantity, side, currentPrice, price);
        Integer orderId = tradeOrderMapper.insert(order);

        // 创建挂单记录
        PendingOrder pendingOrder = new PendingOrder();
        pendingOrder.setUserId(userId);
        pendingOrder.setStockNumber(symbol);
        pendingOrder.setSide(side == Side.BUY ? "buy" : "sell");
        pendingOrder.setQuantity(quantity);
        pendingOrder.setLimitPrice(price);
        pendingOrder.setStatus("pending");
        pendingOrder.setCreateTime(LocalDateTime.now());

        // 将挂单添加到 pending_orders 表
        pendingOrderMapper.insertPendingOrder(pendingOrder);

        // 创建交易记录
        TradeRecord tradeRecord = new TradeRecord();
        tradeRecord.setUserId(userId);
        tradeRecord.setSymbol(symbol);
        tradeRecord.setQuantity(quantity);
        tradeRecord.setPrice(price);
        tradeRecord.setTotalValue(price.multiply(quantity));
        tradeRecord.setTradeType(side == Side.BUY ? "buy" : "sell");
        tradeRecord.setOrderType("limit");

        // 将 LocalDateTime 转换为 Date
        LocalDateTime now = LocalDateTime.now();
        tradeRecord.setTradeTime(Date.from(now.atZone(ZoneId.systemDefault()).toInstant()));

        tradeRecord.setStatus("PENDING");

        // 调用 tradeRecordService 创建交易记录
        tradeRecordService.createTradeRecord(tradeRecord);
    }

    private TradeOrder createMarketOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal currentPrice) {
        TradeOrder order = new TradeOrder();
        order.setUserId(userId);
        order.setSymbol(symbol);
        order.setOrderType(OrderType.MARKET);
        order.setSide(side);
        order.setQuantity(quantity);
        order.setStatus(OrderStatus.PENDING);
        order.setPrice(currentPrice);
        order.setLimitPrice(null);
        return order;
    }

    private TradeOrder createLimitOrder(Integer userId, String symbol, BigDecimal quantity, Side side, BigDecimal currentPrice, BigDecimal expectedPrice) {
        TradeOrder order = new TradeOrder();
        order.setUserId(userId);
        order.setSymbol(symbol);
        order.setOrderType(OrderType.LIMIT);
        order.setSide(side);
        order.setQuantity(quantity);
        order.setPrice(currentPrice);
        order.setStatus(OrderStatus.PENDING);
        order.setLimitPrice(expectedPrice);
        return order;
    }

    public List<TradeOrder> getPendingOrdersByUserId(Integer userId) {
        return tradeOrderMapper.findPendingOrdersByUserId(userId);
    }

    public void executeMarketOrder(Integer orderId) {
        tradeOrderMapper.updateStatus(orderId, OrderStatus.EXECUTED.toString());
    }
}