package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.StockDataBaseMapper;
import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.model.StockInfo;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class StockDataBaseService {
    @Autowired
    private StockDataBaseMapper stockDataBaseMapper;
    public List<Stock> getRecord(){
        return stockDataBaseMapper.findAll();
    }
    public List<Stock> getRecordByStockNumber(String StockNumber){
        return stockDataBaseMapper.findStockNumber(StockNumber);
    }
    public List<StockInfo> getInfoByStockNumber(String StockNumber){
        return stockDataBaseMapper.findStockInfo(StockNumber);
    }
}
