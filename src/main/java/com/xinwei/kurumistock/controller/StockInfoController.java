package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.service.StockInfoService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
public class StockInfoController {

    @Autowired
    private StockInfoService stockInfoService;  // 调用 Service 层

    /**
     * 通过 stockNumber 获取对应的股票信息，包括 stockName
     * @param stockNumber 股票代码
     * @return 股票名称
     */
    @GetMapping("/api/stock_info/{stockNumber}")
    public String getStockName(@PathVariable String stockNumber) {
        List<StockInfo> stockInfos = stockInfoService.getStockInfo(stockNumber);
        if (stockInfos != null && !stockInfos.isEmpty()) {
            return stockInfos.get(0).getStockName();  // 返回第一个匹配的股票名称
        }
        return "Stock not found";  // 未找到对应股票时返回
    }
}
