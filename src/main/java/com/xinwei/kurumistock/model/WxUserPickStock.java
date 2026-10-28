package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import lombok.Data;

import java.time.LocalDateTime;

@Data
@UserOwned
public class WxUserPickStock {
    private String stockNumber;        // 股票代码
    private Integer userId;            // 用户ID
    private LocalDateTime pickTime;    // 选择时间
    private Integer importanceRate;    // 关注度
}
