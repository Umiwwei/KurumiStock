package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.json.JSONException;
import org.json.JSONObject;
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
    @GetMapping("/{stock_number}")
    public List<Stock> getByStockNumber(@PathVariable String stock_number) {

        return stockDataBaseService.getRecordByStockNumber(stock_number);
    }
    @PostMapping("/{stock_number}")
    public List<Stock> getByStockNumberQuery(@PathVariable String stock_number,
                                             @RequestBody String body) {
        System.out.println(body);
        JSONObject json= null;
        try {
            json = new JSONObject(body);
        } catch (JSONException e) {
            throw new RuntimeException(e);
        }
        return stockDataBaseService.getRecordByStockNumberQuery(stock_number,json);
    }
    @RequestMapping("/info/{stock_number}")
    public List<StockInfo> getStockInfo(@PathVariable String stock_number) {
        return stockDataBaseService.getInfoByStockNumber(stock_number);
    }
}
