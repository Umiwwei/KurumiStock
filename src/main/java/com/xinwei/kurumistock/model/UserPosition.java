package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import lombok.AllArgsConstructor;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;


@AllArgsConstructor
@Data
@UserOwned
public class UserPosition {
    private Integer positionId;

    private Integer userId;

    private String symbol;

    private BigDecimal quantity;

    private BigDecimal entryPrice;

    private LocalDateTime entryTime;

    private String status;
}
