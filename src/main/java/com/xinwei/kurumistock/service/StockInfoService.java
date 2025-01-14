package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.StockInfoMapper;
import com.xinwei.kurumistock.model.StockInfo;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class StockInfoService {

    @Autowired
    private StockInfoMapper stockInfoMapper;  // 注入 Mapper

    /**
     * 根据 stockNumber 查询股票信息
     * @param stockNumber 股票代码
     * @return 股票信息列表
     */
    public List<StockInfo> getStockInfo(String stockNumber) {
        return stockInfoMapper.findStockInfo(stockNumber);  // 调用 Mapper 方法查询
    }

}
