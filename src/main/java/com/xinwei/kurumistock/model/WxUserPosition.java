package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;


@Data
@UserOwned
public class WxUserPosition {
    private Integer positionId;

    private Integer userId;

    private String symbol;

    private BigDecimal quantity;

    private BigDecimal entryPrice;

    private LocalDateTime entryTime;

    private String status;
}
