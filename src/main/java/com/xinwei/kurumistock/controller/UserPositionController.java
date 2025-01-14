package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.model.UserPosition;
import com.xinwei.kurumistock.service.UserPositionService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import com.xinwei.kurumistock.service.AssetService;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.math.BigDecimal;
import java.util.List;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/api/user_positions")
public class UserPositionController {

    private static final Logger log = LoggerFactory.getLogger(UserPositionController.class);
    @Autowired
    private UserPositionService userPositionService;
    @Autowired
    private AssetService assetService;

    @GetMapping("/user/{userId}")
    public List<UserPosition> getPositionsByUserId(@PathVariable int userId) {
        List<UserPosition> userPositions = userPositionService.getPositionsByUserId(userId);
        return userPositions;
    }

    @PostMapping
    public int addPosition(@RequestBody UserPosition userPosition) {
        return userPositionService.addPosition(userPosition);
    }

    @PutMapping("/{positionId}")
    public int updatePosition(@PathVariable int positionId, @RequestBody UserPosition userPosition) {
        userPosition.setPositionId(positionId);
        return userPositionService.updatePosition(userPosition);
    }

    @DeleteMapping("/{positionId}")
    public ResponseEntity<String> deletePosition(@PathVariable int positionId) {
        try {
            // 获取持仓记录
            UserPosition position = userPositionService.getPositionById(positionId);
            if (position == null) {
                return new ResponseEntity<>("未找到该持仓记录", HttpStatus.NOT_FOUND);
            }

            // 卖出持仓中的股票
            BigDecimal quantity = position.getQuantity();
            userPositionService.sellPosition(positionId, quantity);

            // 更新用户资产
            BigDecimal currentPrice = position.getEntryPrice(); // 假设当前价格为持仓的入场价格
            BigDecimal totalValue = currentPrice.multiply(quantity);
            UserAsset userAsset = assetService.getAssetByUserId(position.getUserId());
            if (userAsset != null) {
                // 卖出股票，增加余额
                userAsset.setAccountBalance(userAsset.getAccountBalance().add(totalValue));
                // 更新总资产
                userAsset.setTotalAssets(userAsset.getAccountBalance().add(userAsset.getPositionValue()));
                assetService.updateAsset(userAsset);
            }

            // 删除持仓记录
            userPositionService.deletePosition(positionId);

            return new ResponseEntity<>("持仓删除成功", HttpStatus.OK);
        } catch (Exception e) {
            log.error("删除持仓失败: " + e.getMessage());
            return new ResponseEntity<>("删除持仓失败", HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }

    @GetMapping("/export/{userId}")
    public ResponseEntity<String> exportPositionsToFile(@PathVariable int userId) {
        File directory = new File("D:\\user_positions");

        // 如果目录不存在，则创建目录
        if (!directory.exists()) {
            if (directory.mkdirs()) {
                log.info("Directory created: " + directory.getAbsolutePath());
            } else {
                log.error("Failed to create directory: " + directory.getAbsolutePath());
                return new ResponseEntity<>("Failed to create directory", HttpStatus.INTERNAL_SERVER_ERROR);
            }
        }

        try {
            List<UserPosition> positions = userPositionService.getPositionsByUserId(userId);
            File file = new File(directory, "user_positions_" + userId + ".txt");

            // 使用 BufferedWriter 写入文件
            try (BufferedWriter writer = new BufferedWriter(new FileWriter(file))) {
                // 写入标题行
                writer.write("Position ID | Symbol | Quantity | Entry Price | Entry Time | Status");
                writer.newLine();

                // 写入持仓数据
                for (UserPosition position : positions) {
                    writer.write(position.getPositionId() + " | " + position.getSymbol() + " | " +
                            position.getQuantity() + " | " + position.getEntryPrice() + " | " +
                            position.getEntryTime() + " | " + position.getStatus());
                    writer.newLine();
                }
            }

            log.info("Successfully exported positions to file: " + file.getAbsolutePath());
            return new ResponseEntity<>("File exported successfully: " + file.getAbsolutePath(), HttpStatus.OK);
        } catch (IOException e) {
            log.error("Error exporting positions to file: " + e.getMessage());
            return new ResponseEntity<>("Failed to export file", HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }

    @PostMapping("/sell/{positionId}")
    public ResponseEntity<String> sellPosition(
            @PathVariable int positionId,
            @RequestBody SellPositionRequest request) {
        try {
            // 获取持仓记录
            UserPosition position = userPositionService.getPositionById(positionId);
            if (position == null) {
                return new ResponseEntity<>("未找到该持仓记录", HttpStatus.NOT_FOUND);
            }

            // 卖出持仓
            userPositionService.sellPosition(positionId, request.getQuantity());

            return new ResponseEntity<>("卖出成功", HttpStatus.OK);
        } catch (Exception e) {
            log.error("卖出操作失败: " + e.getMessage());
            return new ResponseEntity<>("卖出操作失败", HttpStatus.INTERNAL_SERVER_ERROR);
        }
    }
}