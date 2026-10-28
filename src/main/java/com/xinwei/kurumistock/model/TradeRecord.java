package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import lombok.Data;
import lombok.ToString;

import java.math.BigDecimal;
import java.util.Date;

@ToString
@Data
@UserOwned
public class TradeRecord {
    private Integer tradeId;
    private Integer userId;
    private String symbol;
    private String orderType;
    private String tradeType;
    private BigDecimal quantity;
    private BigDecimal price;
    private BigDecimal totalValue;
    private Date tradeTime;
    private String status;
    private String remarks;
}

