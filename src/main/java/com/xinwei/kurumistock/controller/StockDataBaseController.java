package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.springframework.beans.factory.annotation.Autowired;

import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/stock_data")
public class StockDataBaseController {
    @Autowired
    StockDataBaseService stockDataBaseService;
    @GetMapping
    public List<Stock> getStockData() {
    return stockDataBaseService.getRecord();
    }
    @RequestMapping("/{stock_number}")
    public List<Stock> getByStockNumber(@PathVariable String stock_number) {
        return stockDataBaseService.getRecordByStockNumber(stock_number);
    }
    @RequestMapping("/info/{stock_number}")
    public List<StockInfo> getStockInfo(@PathVariable String stock_number) {
        return stockDataBaseService.getInfoByStockNumber(stock_number);
    }
}
