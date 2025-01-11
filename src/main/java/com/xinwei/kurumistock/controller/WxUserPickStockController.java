package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxUserPickStock;
import com.xinwei.kurumistock.service.WxUserPickStockService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.util.List;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/wxstock/user_pick_stock")
public class WxUserPickStockController {

    @Autowired
    private WxUserPickStockService userPickStockService;

    // 获取用户所有自选股票
    @GetMapping("/user/{userId}")
    public List<WxUserPickStock> getPickStocksByUserId(@PathVariable int userId) {
        return userPickStockService.getPickStocksByUserId(userId);
    }

    // 添加自选股票
    @PostMapping("/add")
    public ResponseEntity<String> addPickStock(@RequestBody WxUserPickStock userPickStock) {
        int result = userPickStockService.addPickStock(userPickStock);
        if (result > 0) {
            return ResponseEntity.ok("Stock added to your pick list.");
        } else {
            return ResponseEntity.status(500).body("Failed to add stock.");
        }
    }

    // 更新自选股票关注度
    @PutMapping("/{stockNumber}")
    public ResponseEntity<String> updatePickStock(@PathVariable String stockNumber, @RequestBody WxUserPickStock userPickStock) {
        userPickStock.setStockNumber(stockNumber);
        int result = userPickStockService.updatePickStock(userPickStock);
        if (result > 0) {
            return ResponseEntity.ok("Stock updated successfully.");
        } else {
            return ResponseEntity.status(500).body("Failed to update stock.");
        }
    }

    // 删除自选股票
    @DeleteMapping("/{stockNumber}/{userId}")
    public ResponseEntity<String> deletePickStock(@PathVariable String stockNumber, @PathVariable int userId) {
        int result = userPickStockService.deletePickStock(stockNumber, userId);
        if (result > 0) {
            return ResponseEntity.ok("Stock removed from your pick list.");
        } else {
            return ResponseEntity.status(500).body("Failed to remove stock.");
        }
    }

}
