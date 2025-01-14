package com.xinwei.kurumistock.model;

import lombok.AllArgsConstructor;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;


@AllArgsConstructor
@Data
public class UserPosition {
    private Integer positionId;

    private Integer userId;

    private String symbol;

    private BigDecimal quantity;

    private BigDecimal entryPrice;

    private LocalDateTime entryTime;

    private String status;
}
