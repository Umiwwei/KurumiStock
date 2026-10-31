package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.WxStockMapper;
import com.xinwei.kurumistock.marketdata.MarketDataReader;
import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import org.springframework.stereotype.Service;

import java.time.format.DateTimeFormatter;
import java.util.List;

/**
 * 小程序的行情接口。最新价来自 latest_quote；旧表的买卖量、换手率新表里没有，固定为 0。
 */
@Service
public class WxStockService {

    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final WxStockMapper wxStockMapper;
    private final MarketDataReader reader;

    public WxStockService(WxStockMapper wxStockMapper, MarketDataReader reader) {
        this.wxStockMapper = wxStockMapper;
        this.reader = reader;
    }

    /** 没有行情时返回 null。 */
    public WxStock getWxStockByNumber(String stockNumber) {
        return reader.latestQuote(stockNumber).map(this::toWxStock).orElse(null);
    }

    public List<WxStock> getAllWxStocks() {
        return reader.allQuotes().stream().map(this::toWxStock).toList();
    }

    public List<WxStockInfo> getInfoByStockName(String stockName) {
        return wxStockMapper.findStockInfo(stockName);
    }

    private WxStock toWxStock(MarketDataReader.Quote q) {
        WxStock s = new WxStock();
        s.setStock_number(q.symbol());
        s.setGet_time(reader.toLocal(q.ts()).format(TIME));
        s.setNew_price(q.price().doubleValue());
        return s;
    }
}
