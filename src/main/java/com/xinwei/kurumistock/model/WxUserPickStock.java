package com.xinwei.kurumistock.model;

import lombok.Data;

import java.time.LocalDateTime;

@Data
public class WxUserPickStock {
    private String stockNumber;        // 股票代码
    private Integer userId;            // 用户ID
    private LocalDateTime pickTime;    // 选择时间
    private Integer importanceRate;    // 关注度
}
