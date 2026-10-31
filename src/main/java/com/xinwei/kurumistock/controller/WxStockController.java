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

    // 行情只由 marketdata 写入 latest_quote（ADR 0008），原来写 stock_data_realtime 的 POST、DELETE 已删除

    /** 最新价（latest_quote）；没有行情时返回 200 和空响应体，和原来一样。 */
    @GetMapping("/{stockNumber}")
    public ResponseEntity<WxStock> getWxStockByNumber(@PathVariable String stockNumber) {
        return ResponseEntity.ok(wxStockService.getWxStockByNumber(stockNumber));
    }

    /** 所有股票的最新价，按代码排序。 */
    @GetMapping("/all")
    public ResponseEntity<List<WxStock>> getAllWxStocks() {
        return  ResponseEntity.ok(wxStockService.getAllWxStocks());
    }


    @RequestMapping("/info/{stock_name}")
    public ResponseEntity<List<WxStockInfo>> getStockInfo(@PathVariable String stock_name) {
        return ResponseEntity.ok(wxStockService.getInfoByStockName(stock_name));
    }
}
