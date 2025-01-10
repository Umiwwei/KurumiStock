package com.xinwei.wexin.controller;

import com.xinwei.wexin.model.WxUserPickStock;
import com.xinwei.wexin.service.WxUserPickStockService;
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
@RequestMapping("/wx/user_pick_stock")
public class WxUserPickStockController {

    @Autowired
    private WxUserPickStockService userPickStockService;

    // 获取用户所有自选股票
    @GetMapping("/user/{userId}")
    public List<WxUserPickStock> getPickStocksByUserId(@PathVariable int userId) {
        return userPickStockService.getPickStocksByUserId(userId);
    }

    // 添加自选股票
    @PostMapping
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

    // 导出自选股票数据到文件
    @GetMapping("/export/{userId}")
    public ResponseEntity<String> exportPickStocks(@PathVariable int userId) {
        try {
            List<WxUserPickStock> stocks = userPickStockService.getPickStocksByUserId(userId);
            File file = new File("D:/user_pick_stock/user_pick_stock_" + userId + ".txt");

            // 如果目录不存在，创建目录
            file.getParentFile().mkdirs();

            try (BufferedWriter writer = new BufferedWriter(new FileWriter(file))) {
                writer.write("Stock Number | User ID | Pick Time | Importance Rate");
                writer.newLine();
                for (WxUserPickStock stock : stocks) {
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
        List<WxUserPickStock> stocks = userPickStockService.getPickStocksByUserId(userId);
        int totalStocks = stocks.size();
        double averageImportance = stocks.stream()
                .mapToInt(WxUserPickStock::getImportanceRate)
                .average()
                .orElse(0.0);

        return ResponseEntity.ok("Total Stocks: " + totalStocks + ", Average Importance Rate: " + averageImportance);
    }

}
