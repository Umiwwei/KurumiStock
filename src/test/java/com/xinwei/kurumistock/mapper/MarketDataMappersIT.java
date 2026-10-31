package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

/** 行情的读接口已经改用 jOOQ（StockDataBaseServiceIT），这里只剩 stock_info 的 Mapper。 */
class MarketDataMappersIT extends IntegrationTest {

    // 用测试专用代码，避免和真实股票数据冲突
    static final String CODE = "T00001";

    @Autowired TestData data;
    @Autowired StockInfoMapper stockInfoMapper;
    @Autowired WxStockMapper wxStockMapper;

    @BeforeEach
    void setUp() {
        data.stockInfo(CODE, "测试银行", "深圳证券交易所");
    }

    @Test
    void stockInfo() {
        assertThat(stockInfoMapper.findStockInfo(CODE)).extracting(StockInfo::getStockName).containsExactly("测试银行");

        List<WxStockInfo> wx = wxStockMapper.findStockInfo("测试银行");
        assertThat(wx).hasSize(1);
        assertThat(wx.get(0).getStock_number()).isEqualTo(CODE);
        assertThat(wx.get(0).getExchange_place()).isEqualTo("深圳证券交易所");
    }
}
