package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.RealStock;
import com.xinwei.kurumistock.model.StockDataHistory;
import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/stock_data")
public class StockDataBaseController {
    @Autowired
    StockDataBaseService stockDataBaseService;

    /**获取股票历史数据的所有，不常用,测试用**/
    @GetMapping
    public ResponseEntity<List<StockDataHistory>> getStockData() {
        return ResponseEntity.ok(stockDataBaseService.getRecord());
    }

    /**根据股票的编号获取历史的数据，调试用的**/
    @GetMapping("/{stock_number}")
    public ResponseEntity<List<StockDataHistory>> getByStockNumber(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getRecordByStockNumber(stock_number));
    }

    /**根据传入的数据，进行查询股票的历史数据**/
    @PostMapping("/{stock_number}")
    public ResponseEntity<List<StockDataHistory>> getByStockNumberQuery(@PathVariable String stock_number,
                                                                        @RequestBody String body) {
        System.out.println(body);
        JSONObject json = new JSONObject(body);
        return ResponseEntity.ok(stockDataBaseService.getRecordByStockNumberQuery(stock_number, json));
    }

    /**根据传入的股票代码获取股票的信息**/
    @RequestMapping("/info/{stock_number}")
    public ResponseEntity<List<StockInfo>> getStockInfo(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getInfoByStockNumber(stock_number));
    }

    /**查询最近的股票实时的信息**/
    @RequestMapping("/real/recent/{stock_number}")
    public ResponseEntity<List<RealStock>> getRecentRealStock(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getRecentRealStockByStockNumber(stock_number));
    }

    /**根据传入的股票代码获取实时的股票的信息**/
    @RequestMapping("/real/{stock_number}")
    public ResponseEntity<List<RealStock>> getRealStock(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getRealInfoByStockNumber(stock_number));
    }

    /**判断挂单是否可执行**/
    @GetMapping("/order/executable")
    public ResponseEntity<Boolean> isOrderExecutable(
            @RequestParam String stockNumber,
            @RequestParam double expectedPrice,
            @RequestParam String orderType) {
        boolean isExecutable = stockDataBaseService.isOrderExecutable(stockNumber, expectedPrice, orderType);
        return ResponseEntity.ok(isExecutable);
    }
}