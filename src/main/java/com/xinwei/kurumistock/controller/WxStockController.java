package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import com.xinwei.kurumistock.service.WxStockService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/wxstock")
public class WxStockController {

    private final WxStockService wxStockService;

    public WxStockController(WxStockService wxStockService) {
        this.wxStockService = wxStockService;
    }

    @PostMapping
    public String addWxStock(@RequestBody WxStock wxStock) {
        int result = wxStockService.addWxStock(wxStock);
        return result > 0 ? "Success" : "Failed";
    }

    @GetMapping("/{stockNumber}")
    public ResponseEntity<WxStock> getWxStockByNumber(@PathVariable String stockNumber) {
        return ResponseEntity.ok(wxStockService.getWxStockByNumber(stockNumber));
    }

    @GetMapping("/all")
    public ResponseEntity<List<WxStock>> getAllWxStocks() {
        return  ResponseEntity.ok(wxStockService.getAllWxStocks());
    }

    @DeleteMapping("/{stockNumber}")
    public String deleteWxStockByNumber(@PathVariable String stockNumber) {
        int result = wxStockService.deleteWxStockByNumber(stockNumber);
        return result > 0 ? "Success" : "Failed";
    }

    @RequestMapping("/info/{stockName}")
    public ResponseEntity<List<WxStockInfo>> getStockInfo(@PathVariable String stockName) {
        return ResponseEntity.ok(wxStockService.getInfoByStockName(stockName));
    }
}
