package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserPickStock;
import com.xinwei.kurumistock.service.UserPickStockService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;
import org.springframework.http.ResponseEntity;

import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.IOException;
import java.util.List;
import java.io.File;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/api/user_pick_stock")
public class UserPickStockController {

    @Autowired
    private UserPickStockService userPickStockService;

    // 获取用户所有自选股票
    @GetMapping("/user/{userId}")
    public List<UserPickStock> getPickStocksByUserId(@PathVariable int userId) {
        return userPickStockService.getPickStocksByUserId(userId);
    }

    // 添加自选股票
    @PostMapping
    public ResponseEntity<String> addPickStock(@RequestBody UserPickStock userPickStock) {
        int result = userPickStockService.addPickStock(userPickStock);
        if (result > 0) {
            return ResponseEntity.ok("Stock added to your pick list.");
        } else {
            return ResponseEntity.status(500).body("Failed to add stock.");
        }
    }

    // 更新自选股票关注度
    @PutMapping("/{stockNumber}")
    public ResponseEntity<String> updatePickStock(@PathVariable String stockNumber, @RequestBody UserPickStock userPickStock) {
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

    // 导出自选股票数据到文件
    @GetMapping("/export/{userId}")
    public ResponseEntity<String> exportPickStocks(@PathVariable int userId) {
        try {
            List<UserPickStock> stocks = userPickStockService.getPickStocksByUserId(userId);
            File file = new File("D:/user_pick_stock/user_pick_stock_" + userId + ".txt");

            // 如果目录不存在，创建目录
            file.getParentFile().mkdirs();

            try (BufferedWriter writer = new BufferedWriter(new FileWriter(file))) {
                writer.write("Stock Number | User ID | Pick Time | Importance Rate");
                writer.newLine();
                for (UserPickStock stock : stocks) {
                    writer.write(stock.getStockNumber() + " | " + stock.getUserId() + " | " + stock.getPickTime() + " | " + stock.getImportanceRate());
                    writer.newLine();
                }
            }

            return ResponseEntity.ok("Exported successfully to: " + file.getAbsolutePath());
        } catch (IOException e) {
            return ResponseEntity.status(500).body("Failed to export file.");
        }
    }


    // 打印统计信息
    @GetMapping("/stats/{userId}")
    public ResponseEntity<String> printStats(@PathVariable int userId) {
        List<UserPickStock> stocks = userPickStockService.getPickStocksByUserId(userId);
        int totalStocks = stocks.size();
        double averageImportance = stocks.stream()
                .mapToInt(UserPickStock::getImportanceRate)
                .average()
                .orElse(0.0);

        return ResponseEntity.ok("Total Stocks: " + totalStocks + ", Average Importance Rate: " + averageImportance);
    }

}
