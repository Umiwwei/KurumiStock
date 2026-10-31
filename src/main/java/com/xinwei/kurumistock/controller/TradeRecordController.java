package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.TradeRecord;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.TradeRecordService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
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
        return ResponseEntity.ok(ownedRecord(tradeId));
    }

    // 交易记录只由交易流程（TradeOrderService、PendingOrderService）写入，下面三个写接口只给管理员修正数据
    // 创建交易记录
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping
    public ResponseEntity<Void> createTradeRecord(@RequestBody TradeRecord tradeRecord) {
        tradeRecordService.createTradeRecord(tradeRecord);
        return ResponseEntity.ok().build();
    }

    // 更新交易记录
    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/{tradeId}")
    public ResponseEntity<Void> updateTradeRecord(@PathVariable Integer tradeId, @RequestBody TradeRecord tradeRecord) {
        TradeRecord existing = ownedRecord(tradeId);
        tradeRecord.setTradeId(tradeId);
        tradeRecord.setUserId(existing.getUserId());
        tradeRecordService.updateTradeRecord(tradeRecord);
        return ResponseEntity.ok().build();
    }

    // 删除交易记录
    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/{tradeId}")
    public ResponseEntity<Void> deleteTradeRecord(@PathVariable Integer tradeId) {
        tradeRecordService.deleteTradeRecord(tradeId, ownedRecord(tradeId).getUserId());
        return ResponseEntity.ok().build();
    }

    @GetMapping("/export")
    public ResponseEntity<byte[]> exportTradeRecords(@RequestParam List<Integer> tradeIds) {
        // 检查 tradeIds 是否为空
        if (tradeIds == null || tradeIds.isEmpty()) {
            return ResponseEntity.badRequest().body("tradeIds 参数不能为空".getBytes(StandardCharsets.UTF_8));
        }

        // 获取交易记录，过滤掉 null 值
        List<TradeRecord> tradeRecords = tradeIds.stream()
                .map(this::ownedRecord)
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
                .map(this::ownedRecord)
                .collect(Collectors.toList());
        String printContent = tradeRecordService.printTradeRecords(tradeRecords);
        return ResponseEntity.ok(printContent);
    }

    /** 只能读写自己的交易记录（管理员除外），否则 404。 */
    private TradeRecord ownedRecord(Integer tradeId) {
        return CurrentUser.requireOwned(tradeRecordService.getTradeRecordById(tradeId), TradeRecord::getUserId);
    }
}
