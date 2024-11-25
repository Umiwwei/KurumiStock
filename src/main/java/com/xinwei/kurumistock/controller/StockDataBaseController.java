package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/stock_data")
public class StockDataBaseController {
    StockDataBaseService stockDataBaseService;
    @GetMapping
    public List<Stock> getStockData() {
    return stockDataBaseService.getRecord();
    }
}
