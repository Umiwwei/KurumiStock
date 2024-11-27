package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:8081")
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
        System.out.println("收到");
        return stockDataBaseService.getRecordByStockNumber(stock_number);
    }
}
