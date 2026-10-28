package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxUserPosition;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.WxUserPositionService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.util.List;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/wxstock/user_positions")
public class WxUserPositionController {

    private static final Logger log = LoggerFactory.getLogger(WxUserPositionController.class);
    @Autowired
    private WxUserPositionService userPositionService;

    @GetMapping("/user/{userId}")
    public List<WxUserPosition> getPositionsByUserId(@PathVariable int userId) {
        List<WxUserPosition> userPositions = userPositionService.getPositionsByUserId(userId);
        return userPositions;
    }

    @PostMapping
    public int addPosition(@RequestBody WxUserPosition userPosition) {
        return userPositionService.addPosition(userPosition);
    }

    @PutMapping("/{positionId}")
    public int updatePosition(@PathVariable int positionId, @RequestBody WxUserPosition userPosition) {
        WxUserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), WxUserPosition::getUserId);
        userPosition.setPositionId(positionId);
        userPosition.setUserId(existing.getUserId());
        return userPositionService.updatePosition(userPosition);
    }

    @DeleteMapping("/{positionId}")
    public int deletePosition(@PathVariable int positionId) {
        WxUserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), WxUserPosition::getUserId);
        return userPositionService.deletePosition(positionId, existing.getUserId());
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
            List<WxUserPosition> positions = userPositionService.getPositionsByUserId(userId);
            File file = new File(directory, "user_positions_" + userId + ".txt");

            // 使用 BufferedWriter 写入文件
            try (BufferedWriter writer = new BufferedWriter(new FileWriter(file))) {
                // 写入标题行
                writer.write("Position ID | Symbol | Quantity | Entry Price | Entry Time | Status");
                writer.newLine();

                // 写入持仓数据
                for (WxUserPosition position : positions) {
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

}
