package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import com.xinwei.kurumistock.service.WxStockService;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/wxstock")
public class WxStockController {

    private final WxStockService wxStockService;

    public WxStockController(WxStockService wxStockService) {
        this.wxStockService = wxStockService;
    }

    // 直接写 stock_data_realtime，dev 下撮合和市价单会读到这张表（QuoteService），只给管理员
    @PreAuthorize("hasRole('ADMIN')")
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

//    @PutMapping
//    public String updateWxStock(@RequestBody WxStock wxStock) {
//        int result = wxStockService.updateWxStock(wxStock);
//        return result > 0 ? "Success" : "Failed";
//    }

    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/{stockNumber}")
    public String deleteWxStockByNumber(@PathVariable String stockNumber) {
        int result = wxStockService.deleteWxStockByNumber(stockNumber);
        return result > 0 ? "Success" : "Failed";
    }


    @RequestMapping("/info/{stock_name}")
    public ResponseEntity<List<WxStockInfo>> getStockInfo(@PathVariable String stock_name) {
        return ResponseEntity.ok(wxStockService.getInfoByStockName(stock_name));
    }
}
