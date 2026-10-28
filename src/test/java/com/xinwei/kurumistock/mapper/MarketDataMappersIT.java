package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class MarketDataMappersIT extends IntegrationTest {

    // 用测试专用代码，避免和真实股票数据冲突
    static final String CODE = "T00001";
    static final DateTimeFormatter TS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    @Autowired TestData data;
    @Autowired StockInfoMapper stockInfoMapper;
    @Autowired StockDataBaseMapper stockDataBaseMapper;
    @Autowired RealStockDataMapper realStockDataMapper;
    @Autowired WxStockMapper wxStockMapper;

    @BeforeEach
    void setUp() {
        data.stockInfo(CODE, "测试银行", "深圳证券交易所");
        data.dailyBar(CODE, "2026-10-01 15:00:00", 10.0, 10.5);
        data.dailyBar(CODE, "2026-10-02 15:00:00", 10.5, 10.2);
    }

    @Test
    void stockInfo() {
        assertThat(stockInfoMapper.findStockInfo(CODE)).extracting(StockInfo::getStockName).containsExactly("测试银行");

        List<WxStockInfo> wx = wxStockMapper.findStockInfo("测试银行");
        assertThat(wx).hasSize(1);
        assertThat(wx.get(0).getStock_number()).isEqualTo(CODE);
        assertThat(wx.get(0).getExchange_place()).isEqualTo("深圳证券交易所");
    }

    @Test
    void dailyHistory() {
        List<StockDataHistory> bars = stockDataBaseMapper.findStockNumber(CODE);
        assertThat(bars).hasSize(2);
        assertThat(bars.get(0).getGetTime()).startsWith("2026-10-0");
        assertThat(stockDataBaseMapper.findAll()).extracting(StockDataHistory::getStockNumber).contains(CODE);

        List<StockDataHistory> since = stockDataBaseMapper.findStockByParams(Map.of("stockNumber", CODE, "beginTime", "2026-10-02"));
        assertThat(since).hasSize(1);
        assertThat(since.get(0).getClosePrice()).isEqualTo(10.2);
    }

    @Test
    void detailedQueryFiltersByNameAndExchange() {
        List<StockDetailQuery> rows = stockDataBaseMapper.detailedFind("", "测试", "sz", "2026-10-02", "2026-10-03", 0, 10);
        assertThat(rows).hasSize(1);
        assertThat(rows.get(0).getStockName()).isEqualTo("测试银行");

        assertThat(stockDataBaseMapper.detailedFind("", "测试", "sh", "", "", 0, 10)).isEmpty();
    }

    @Test
    void realtimeTicks() {
        LocalDateTime now = LocalDateTime.now().withNano(0);
        data.tick(CODE, now.minusHours(30).format(TS), 9.9);
        data.tick(CODE, now.minusHours(1).format(TS), 10.1);
        data.tick(CODE, now.format(TS), 10.3);

        assertThat(realStockDataMapper.findRealStockDataByStockNumber(CODE, now.minusHours(2).format(TS)))
                .extracting(RealStock::getNewPrice).containsExactlyInAnyOrder(10.1, 10.3);
        // 最近 23 小时，按时间倒序
        assertThat(realStockDataMapper.findRecentRealStockDataByStockNumber(CODE))
                .extracting(RealStock::getNewPrice).containsExactly(10.3, 10.1);
    }

    @Test
    void wxRealtime() {
        WxStock tick = new WxStock();
        tick.setStock_number(CODE);
        tick.setGet_time(LocalDateTime.now().format(TS));
        tick.setNew_price(10.8);
        tick.setBuy_vol(100);
        tick.setSell_vol(200);
        tick.setTurnover_rate(0.5);
        assertThat(wxStockMapper.insertWxStock(tick)).isEqualTo(1);

        WxStock latest = wxStockMapper.selectWxStockByNumber(CODE);
        assertThat(latest.getStock_number()).isEqualTo(CODE);
        assertThat(latest.getNew_price()).isEqualTo(10.8);
        assertThat(wxStockMapper.selectAllWxStocks()).hasSize(1);

        assertThat(wxStockMapper.deleteWxStockByNumber(CODE)).isEqualTo(1);
        assertThat(wxStockMapper.selectWxStockByNumber(CODE)).isNull();
    }
}
