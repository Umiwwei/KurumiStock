package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.Date;

import static org.assertj.core.api.Assertions.assertThat;

class TradingMappersIT extends IntegrationTest {

    /** 不存在的用户 ID，用来验证写操作的 SQL 带了 user_id 条件。 */
    static final int OTHER_USER = -1;

    @Autowired TestData data;
    @Autowired TradeOrderMapper tradeOrderMapper;
    @Autowired TradeRecordMapper tradeRecordMapper;
    @Autowired PendingOrderMapper pendingOrderMapper;
    @Autowired UserPositionMapper userPositionMapper;
    @Autowired UserPickStockMapper userPickStockMapper;
    @Autowired WxUserPositionMapper wxUserPositionMapper;
    @Autowired WxUserPickStockMapper wxUserPickStockMapper;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
    }

    @Test
    void tradeOrders() {
        TradeOrder order = new TradeOrder();
        order.setUserId(userId);
        order.setSymbol("000001");
        order.setOrderType(OrderType.LIMIT);
        order.setSide(Side.BUY);
        order.setQuantity(new BigDecimal("100"));
        order.setPrice(new BigDecimal("8.5"));
        order.setLimitPrice(new BigDecimal("8.0"));
        order.setStatus(OrderStatus.PENDING);

        assertThat(tradeOrderMapper.insert(order)).isEqualTo(1);
        assertThat(order.getOrderId()).as("生成的订单 ID 回填到对象上").isNotNull();
        assertThat(tradeOrderMapper.findByOrderId(order.getOrderId()).getSide()).isEqualTo(Side.BUY);
        assertThat(tradeOrderMapper.findPendingOrdersByUserId(userId)).hasSize(1);
        assertThat(tradeOrderMapper.findAllPendingOrders()).extracting(TradeOrder::getOrderId).contains(order.getOrderId());

        tradeOrderMapper.updateStatus(order.getOrderId(), OrderStatus.EXECUTED.toString());
        assertThat(tradeOrderMapper.findPendingOrdersByUserId(userId)).isEmpty();

        tradeOrderMapper.deleteByOrderId(order.getOrderId());
        assertThat(tradeOrderMapper.findByOrderId(order.getOrderId())).isNull();
    }

    @Test
    void tradeRecords() {
        TradeRecord record = new TradeRecord();
        record.setUserId(userId);
        record.setSymbol("000001");
        record.setOrderType("market");
        record.setTradeType("buy");
        record.setQuantity(new BigDecimal("100"));
        record.setPrice(new BigDecimal("8.5"));
        record.setTradeTime(new Date());
        record.setStatus("EXECUTED");
        assertThat(tradeRecordMapper.insertTradeRecord(record)).isEqualTo(1);

        TradeRecord saved = tradeRecordMapper.findTradeRecordsByUserId(userId).get(0);
        assertThat(saved.getSymbol()).isEqualTo("000001");
        assertThat(tradeRecordMapper.findTradeRecordById(saved.getTradeId()).getTradeType()).isEqualTo("buy");

        saved.setRemarks("备注");
        saved.setTotalValue(new BigDecimal("850"));
        // 写操作的 SQL 限定了 user_id，带错用户时一行都不改
        saved.setUserId(OTHER_USER);
        assertThat(tradeRecordMapper.updateTradeRecord(saved)).isZero();
        assertThat(tradeRecordMapper.deleteTradeRecord(saved.getTradeId(), OTHER_USER)).isZero();
        saved.setUserId(userId);
        assertThat(tradeRecordMapper.updateTradeRecord(saved)).isEqualTo(1);
        assertThat(tradeRecordMapper.findTradeRecordById(saved.getTradeId()).getRemarks()).isEqualTo("备注");

        assertThat(tradeRecordMapper.deleteTradeRecord(saved.getTradeId(), userId)).isEqualTo(1);
        assertThat(tradeRecordMapper.findTradeRecordsByUserId(userId)).isEmpty();
    }

    @Test
    void pendingOrders() {
        PendingOrder order = new PendingOrder();
        order.setUserId(userId);
        order.setStockNumber("000001");
        order.setSide("buy");
        order.setQuantity(new BigDecimal("100"));
        order.setLimitPrice(new BigDecimal("8.0"));
        order.setStatus("pending");
        order.setCreateTime(LocalDateTime.now());
        pendingOrderMapper.insertPendingOrder(order);
        assertThat(order.getPendingOrderId()).isNotNull();

        assertThat(pendingOrderMapper.findPendingOrderById(order.getPendingOrderId()).getLimitPrice()).isEqualByComparingTo("8.0");
        assertThat(pendingOrderMapper.findPendingOrdersByUserId(userId)).hasSize(1);
        assertThat(pendingOrderMapper.findAllPendingOrders()).isNotEmpty();

        assertThat(pendingOrderMapper.updatePendingOrderStatus(order.getPendingOrderId(), OTHER_USER, "cancelled", LocalDateTime.now())).isZero();
        assertThat(pendingOrderMapper.deletePendingOrder(order.getPendingOrderId(), OTHER_USER)).isZero();
        pendingOrderMapper.updatePendingOrderStatus(order.getPendingOrderId(), userId, "executed", LocalDateTime.now());
        assertThat(pendingOrderMapper.findPendingOrderById(order.getPendingOrderId()).getStatus()).isEqualTo("executed");

        assertThat(pendingOrderMapper.deletePendingOrder(order.getPendingOrderId(), userId)).isEqualTo(1);
        assertThat(pendingOrderMapper.findPendingOrderById(order.getPendingOrderId())).isNull();
    }

    @Test
    void positions() {
        UserPosition position = new UserPosition(null, userId, "000001", new BigDecimal("100"),
                new BigDecimal("8.5"), LocalDateTime.now(), "open");
        assertThat(userPositionMapper.insertPosition(position)).isEqualTo(1);

        UserPosition saved = userPositionMapper.getPositionsByUserId(userId).get(0);
        assertThat(userPositionMapper.getPositionById(saved.getPositionId()).getSymbol()).isEqualTo("000001");
        assertThat(userPositionMapper.getPositionsByUserIdAndStockNumber(userId, "000001")).hasSize(1);

        saved.setQuantity(new BigDecimal("50"));
        saved.setUserId(OTHER_USER);
        assertThat(userPositionMapper.updatePosition(saved)).isZero();
        assertThat(userPositionMapper.deletePosition(saved.getPositionId(), OTHER_USER)).isZero();
        saved.setUserId(userId);
        assertThat(userPositionMapper.updatePosition(saved)).isEqualTo(1);
        assertThat(userPositionMapper.getPositionById(saved.getPositionId()).getQuantity()).isEqualByComparingTo("50");

        assertThat(userPositionMapper.deletePosition(saved.getPositionId(), userId)).isEqualTo(1);
        assertThat(userPositionMapper.getPositionsByUserId(userId)).isEmpty();
    }

    @Test
    void wxPositions() {
        WxUserPosition position = new WxUserPosition();
        position.setUserId(userId);
        position.setSymbol("600519");
        position.setQuantity(new BigDecimal("10"));
        position.setEntryPrice(new BigDecimal("1500"));
        position.setEntryTime(LocalDateTime.now());
        position.setStatus("open");
        assertThat(wxUserPositionMapper.insertPosition(position)).isEqualTo(1);

        WxUserPosition saved = wxUserPositionMapper.getPositionsByUserId(userId).get(0);
        assertThat(wxUserPositionMapper.getPositionById(saved.getPositionId()).getUserId()).isEqualTo(userId);
        saved.setStatus("closed");
        assertThat(wxUserPositionMapper.updatePosition(saved)).isEqualTo(1);
        assertThat(wxUserPositionMapper.deletePosition(saved.getPositionId(), OTHER_USER)).isZero();
        assertThat(wxUserPositionMapper.deletePosition(saved.getPositionId(), userId)).isEqualTo(1);
    }

    @Test
    void pickStocks() {
        UserPickStock pick = new UserPickStock();
        pick.setUserId(userId);
        pick.setStockNumber("600519");
        pick.setPickTime(LocalDateTime.now());
        pick.setImportanceRate(3);
        assertThat(userPickStockMapper.insertPickStock(pick)).isEqualTo(1);
        assertThat(userPickStockMapper.getPickStocksByUserId(userId)).extracting(UserPickStock::getStockNumber).containsExactly("600519");

        pick.setImportanceRate(5);
        assertThat(userPickStockMapper.updatePickStock(pick)).isEqualTo(1);
        assertThat(userPickStockMapper.getPickStocksByUserId(userId).get(0).getImportanceRate()).isEqualTo(5);
        assertThat(userPickStockMapper.deletePickStock("600519", userId)).isEqualTo(1);

        WxUserPickStock wxPick = new WxUserPickStock();
        wxPick.setUserId(userId);
        wxPick.setStockNumber("000858");
        wxPick.setImportanceRate(1);
        assertThat(wxUserPickStockMapper.insertPickStock(wxPick)).isEqualTo(1);
        assertThat(wxUserPickStockMapper.getPickStocksByUserId(userId)).hasSize(1);
        wxPick.setImportanceRate(2);
        assertThat(wxUserPickStockMapper.updatePickStock(wxPick)).isEqualTo(1);
        assertThat(wxUserPickStockMapper.deletePickStock("000858", userId)).isEqualTo(1);
    }
}
