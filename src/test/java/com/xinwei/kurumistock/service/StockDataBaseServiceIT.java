package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.RealStock;
import com.xinwei.kurumistock.model.StockDataHistory;
import com.xinwei.kurumistock.model.StockDetailQuery;
import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.json.JSONObject;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** 行情页旧接口（/stock_data/*、/wxstock/*）读新表，返回结构沿用旧表的字段。 */
class StockDataBaseServiceIT extends IntegrationTest {

    // 用测试专用代码，避免和真实股票数据冲突
    static final String CODE = "T00001";
    static final DateTimeFormatter TS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    @Autowired TestData data;
    @Autowired StockDataBaseService service;
    @Autowired WxStockService wxStockService;

    @BeforeEach
    void setUp() {
        data.stockInfo(CODE, "测试银行", "深圳证券交易所");
        data.dailyBar(CODE, "2026-10-01 15:00:00", 10.0, 10.5);
        data.dailyBar(CODE, "2026-10-02 15:00:00", 10.5, 10.2);
        data.dailyBar(CODE, "2026-10-05 15:00:00", 10.2, 10.71);
    }

    @Test
    void dailyHistoryIsAscendingWithChangesAgainstThePreviousClose() {
        List<StockDataHistory> bars = service.getRecordByStockNumber(CODE);

        assertThat(bars).extracting(StockDataHistory::getGetTime)
                .containsExactly("2026-10-01 15:00:00", "2026-10-02 15:00:00", "2026-10-05 15:00:00");
        StockDataHistory last = bars.getLast();
        assertThat(last.getOpenPrice()).isEqualTo(10.2);
        assertThat(last.getClosePrice()).isEqualTo(10.71);
        assertThat(last.getTurnover()).isEqualTo(1000);
        assertThat(last.getPriceAmplitude()).as("涨跌额").isEqualTo(0.51);
        assertThat(last.getPriceChange()).as("涨跌幅 %").isEqualTo(5.0);
        // 振幅 =（最高 − 最低）/ 前收盘：(10.71 − 10.2) / 10.2
        assertThat(last.getAmplitude()).isEqualTo(5.0);
        assertThat(last.getTurnoverRate()).as("新表没有换手率").isZero();
        // 第一根的前收盘取不到时，相对开盘价
        assertThat(bars.getFirst().getPriceChange()).isEqualTo(5.0);
    }

    @Test
    void historySinceBeginTimeIsDescendingAndUsesTheEarlierBarAsPreviousClose() {
        List<StockDataHistory> since = service.getRecordByStockNumberQuery(CODE, new JSONObject("{\"beginTime\":\"2026-10-02\"}"));

        assertThat(since).extracting(StockDataHistory::getClosePrice).containsExactly(10.71, 10.2);
        // 10-02 的前收盘是 10-01 的 10.5，虽然 10-01 不在结果里
        assertThat(since.getLast().getPriceAmplitude()).isEqualTo(-0.3);
        assertThat(service.getRecordByStockNumberQuery(CODE, new JSONObject("{}"))).hasSize(3);
    }

    @Test
    void detailQueryFiltersPagesAndCountsTotal() {
        var page = service.getDetailQueryHistory(1, 2, "", "测试", "sz", "", "");
        assertThat(page.getTotal()).isEqualTo(3);
        assertThat(page.getRecords()).extracting(StockDetailQuery::getGetTime)
                .containsExactly("2026-10-05 15:00:00", "2026-10-02 15:00:00");
        assertThat(service.getDetailQueryHistory(2, 2, "", "测试", "sz", "", "").getRecords()).hasSize(1);

        // 时间条件不依赖是否选了交易所
        var range = service.getDetailQueryHistory(1, 10, CODE, "", "", "2026-10-02", "2026-10-03");
        assertThat(range.getRecords()).extracting(StockDetailQuery::getClosePrice).containsExactly(10.2);
        assertThat(service.getDetailQueryHistory(1, 10, "", "测试", "sh", "", "").getRecords()).isEmpty();

        data.quote(CODE, "11.5");
        assertThat(service.getDetailQueryHistory(1, 1, CODE, "", "", "", "").getRecords().getFirst().getRealPrice())
                .isEqualTo(11.5);
    }

    @Test
    void realtimeComesFromMinuteBars() {
        LocalDateTime now = LocalDateTime.now(ZoneId.of("Asia/Shanghai")).withSecond(0).withNano(0);
        data.tick(CODE, now.minusHours(30).format(TS), 9.9);
        data.tick(CODE, now.minusHours(1).format(TS), 10.1);
        data.tick(CODE, now.format(TS), 10.3);

        // 最近 23 小时，按时间倒序
        List<RealStock> recent = service.getRecentRealStockByStockNumber(CODE);
        assertThat(recent).extracting(RealStock::getNewPrice).containsExactly(10.3, 10.1);
        assertThat(recent.getFirst().getGetTime()).isEqualTo(now.format(TS));
        // 今天的，按时间升序（刚过零点时，1 小时前是昨天）
        List<Double> today = service.getRealInfoByStockNumber(CODE).stream().map(RealStock::getNewPrice).toList();
        assertThat(today).endsWith(10.3).doesNotContain(9.9);
        assertThat(service.getRecentRealStockByStockNumber("NOPE")).isEmpty();
    }

    @Test
    void wxStockReadsLatestQuote() {
        data.tick(CODE, "2026-10-28 10:00:00", 10.8);
        data.tick(CODE, "2026-10-28 09:59:00", 9.0); // 更早的成交不覆盖

        WxStock latest = wxStockService.getWxStockByNumber(CODE);
        assertThat(latest.getStock_number()).isEqualTo(CODE);
        assertThat(latest.getNew_price()).isEqualTo(10.8);
        assertThat(latest.getGet_time()).isEqualTo("2026-10-28 10:00:00");
        assertThat(wxStockService.getAllWxStocks()).extracting(WxStock::getStock_number).contains(CODE);
        assertThat(wxStockService.getWxStockByNumber("NOPE")).isNull();
    }
}
