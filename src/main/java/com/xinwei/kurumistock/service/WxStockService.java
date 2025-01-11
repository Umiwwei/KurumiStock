package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.WxStockMapper;
import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class WxStockService {

    private final WxStockMapper wxStockMapper;

    public WxStockService(WxStockMapper wxStockMapper) {
        this.wxStockMapper = wxStockMapper;
    }

    public int addWxStock(WxStock wxStock) {
        return wxStockMapper.insertWxStock(wxStock);
    }

    public WxStock getWxStockByNumber(String stockNumber) {
        return wxStockMapper.selectWxStockByNumber(stockNumber);
    }

    public List<WxStock> getAllWxStocks() {
        return wxStockMapper.selectAllWxStocks();
    }

//    public int updateWxStock(WxStock wxStock) {
//        return wxStockMapper.updateWxStock(wxStock);
//    }

    public int deleteWxStockByNumber(String stockNumber) {
        return wxStockMapper.deleteWxStockByNumber(stockNumber);
    }

    public List<WxStockInfo> getInfoByStockName(String StockName){
        return wxStockMapper.findStockInfo(StockName);
    }
}
