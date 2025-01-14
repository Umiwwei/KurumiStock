package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.TradeRecord;
import com.xinwei.kurumistock.service.TradeRecordService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Objects;
import java.util.stream.Collectors;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/api/trade-records")
public class TradeRecordController {
    private static final Logger log = LoggerFactory.getLogger(TradeRecordController.class);
    @Autowired
    private TradeRecordService tradeRecordService;

    // 获取所有交易记录
    @GetMapping("/user/{userId}")
    public ResponseEntity<List<TradeRecord>> getAllTradeRecords(@PathVariable Integer userId) {
        List<TradeRecord> tradeRecords = tradeRecordService.getAllTradeRecords(userId);
        return ResponseEntity.ok(tradeRecords);
    }

    // 获取单个交易记录
    @GetMapping("/{tradeId}")
    public ResponseEntity<TradeRecord> getTradeRecordById(@PathVariable Integer tradeId) {
        TradeRecord tradeRecord = tradeRecordService.getTradeRecordById(tradeId);
        return tradeRecord != null ? ResponseEntity.ok(tradeRecord) : ResponseEntity.notFound().build();
    }

    // 创建交易记录
    @PostMapping
    public ResponseEntity<Void> createTradeRecord(@RequestBody TradeRecord tradeRecord) {
        tradeRecordService.createTradeRecord(tradeRecord);
        return ResponseEntity.ok().build();
    }

    // 更新交易记录
    @PutMapping("/{tradeId}")
    public ResponseEntity<Void> updateTradeRecord(@PathVariable Integer tradeId, @RequestBody TradeRecord tradeRecord) {
        tradeRecord.setTradeId(tradeId);
        tradeRecordService.updateTradeRecord(tradeRecord);
        return ResponseEntity.ok().build();
    }

    // 删除交易记录
    @DeleteMapping("/{tradeId}")
    public ResponseEntity<Void> deleteTradeRecord(@PathVariable Integer tradeId) {
        tradeRecordService.deleteTradeRecord(tradeId);
        return ResponseEntity.ok().build();
    }
    //支持通过订单 ID 获取交易记录
    @GetMapping("/order/{orderId}")
    public ResponseEntity<TradeRecord> getTradeRecordByOrderId(@PathVariable Integer orderId) {
        TradeRecord tradeRecord = tradeRecordService.getTradeRecordByOrderId(orderId);
        return tradeRecord != null ? ResponseEntity.ok(tradeRecord) : ResponseEntity.notFound().build();
    }

    @GetMapping("/export")
    public ResponseEntity<byte[]> exportTradeRecords(@RequestParam List<Integer> tradeIds) {
        // 检查 tradeIds 是否为空
        if (tradeIds == null || tradeIds.isEmpty()) {
            return ResponseEntity.badRequest().body("tradeIds 参数不能为空".getBytes(StandardCharsets.UTF_8));
        }

        // 获取交易记录，过滤掉 null 值
        List<TradeRecord> tradeRecords = tradeIds.stream()
                .map(tradeRecordService::getTradeRecordById)
                .filter(Objects::nonNull)
                .collect(Collectors.toList());

        // 如果 tradeRecords 为空，返回错误响应
        if (tradeRecords.isEmpty()) {
            return ResponseEntity.badRequest().body("未找到对应的交易记录".getBytes(StandardCharsets.UTF_8));
        }

        try {
            // 导出交易记录为 TXT
            byte[] exportData = tradeRecordService.exportTradeRecords(tradeRecords);

            // 设置响应头，支持文件下载
            HttpHeaders headers = new HttpHeaders();
            headers.setContentType(MediaType.TEXT_PLAIN); // 文本文件类型
            headers.setContentDispositionFormData("attachment", "trade_records.txt"); // 文件名

            // 返回文件数据
            return ResponseEntity.ok()
                    .headers(headers)
                    .body(exportData);
        } catch (Exception e) {
            // 处理导出失败的情况
            log.error("导出交易记录失败: ", e);
            return ResponseEntity.internalServerError().body("导出失败".getBytes(StandardCharsets.UTF_8));
        }
    }

    // 打印交易记录
    @GetMapping("/print")
    public ResponseEntity<String> printTradeRecords(@RequestParam List<Integer> tradeIds) {
        List<TradeRecord> tradeRecords = tradeIds.stream()
                .map(tradeRecordService::getTradeRecordById)
                .collect(Collectors.toList());
        String printContent = tradeRecordService.printTradeRecords(tradeRecords);
        return ResponseEntity.ok(printContent);
    }
}

