package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.TradeRecordMapper;
import com.xinwei.kurumistock.model.TradeRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.util.List;

@Service
public class TradeRecordService {


    private static final Logger log = LoggerFactory.getLogger(TradeRecordService.class);
    @Autowired
    private TradeRecordMapper tradeRecordMapper;


    // 创建交易记录
    public void createTradeRecord(TradeRecord tradeRecord) {
        log.info(tradeRecord.toString());
        tradeRecordMapper.insertTradeRecord(tradeRecord);
    }

    // 更新交易记录
    public void updateTradeRecord(TradeRecord tradeRecord) {
        tradeRecordMapper.updateTradeRecord(tradeRecord);
    }

    // 删除交易记录
    public void deleteTradeRecord(Integer tradeId) {
        tradeRecordMapper.deleteTradeRecord(tradeId);
    }

    // 获取用户的所有交易记录
    public List<TradeRecord> getAllTradeRecords(Integer userId) {
        return tradeRecordMapper.findTradeRecordsByUserId(userId);
    }

    // 获取单个交易记录
    public TradeRecord getTradeRecordById(Integer tradeId) {
        return tradeRecordMapper.findTradeRecordById(tradeId);
    }
    public TradeRecord getTradeRecordByOrderId(Integer orderId) {
        return tradeRecordMapper.findTradeRecordByOrderId(orderId);
    }

    public byte[] exportTradeRecords(List<TradeRecord> tradeRecords) {
        // 使用 StringBuilder 构建文本内容
        StringBuilder exportContent = new StringBuilder();

        // 添加标题行
        exportContent.append("Trade ID | Symbol | Order Type | Trade Type | Quantity | Price | Total Value | Trade Time | Status | Remarks\n");

        // 遍历交易记录，填充数据
        for (TradeRecord record : tradeRecords) {
            exportContent.append(record.getTradeId()).append(" | ")
                    .append(record.getSymbol()).append(" | ")
                    .append(record.getOrderType()).append(" | ")
                    .append(record.getTradeType()).append(" | ")
                    .append(record.getQuantity()).append(" | ")
                    .append(record.getPrice()).append(" | ")
                    .append(record.getTotalValue()).append(" | ")
                    .append(record.getTradeTime()).append(" | ")
                    .append(record.getStatus()).append(" | ")
                    .append(record.getRemarks()).append("\n");
        }

        // 将文本内容转换为字节数组并返回
        return exportContent.toString().getBytes(StandardCharsets.UTF_8);
    }

    // 打印交易记录，生成可打印的 HTML 内容
    public String printTradeRecords(List<TradeRecord> tradeRecords) {
        StringBuilder printContent = new StringBuilder("<html><body><h2>Trade Records</h2><table border='1'><tr><th>Trade ID</th><th>Symbol</th><th>Order Type</th><th>Trade Type</th><th>Quantity</th><th>Price</th><th>Total Value</th><th>Trade Time</th><th>Status</th><th>Remarks</th></tr>");

        for (TradeRecord record : tradeRecords) {
            printContent.append("<tr>")
                    .append("<td>").append(record.getTradeId()).append("</td>")
                    .append("<td>").append(record.getSymbol()).append("</td>")
                    .append("<td>").append(record.getOrderType()).append("</td>")
                    .append("<td>").append(record.getTradeType()).append("</td>")
                    .append("<td>").append(record.getQuantity()).append("</td>")
                    .append("<td>").append(record.getPrice()).append("</td>")
                    .append("<td>").append(record.getTotalValue()).append("</td>")
                    .append("<td>").append(record.getTradeTime()).append("</td>")
                    .append("<td>").append(record.getStatus()).append("</td>")
                    .append("<td>").append(record.getRemarks()).append("</td>")
                    .append("</tr>");
        }

        printContent.append("</table></body></html>");

        return printContent.toString();
    }
}
