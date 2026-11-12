package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@UserOwned
public class PendingOrder {
    private Integer pendingOrderId; // 挂单唯一标识
    private Integer userId;         // 用户ID
    private String stockNumber;     // 股票代码
    private String side;            // 交易方向（buy/sell）
    private BigDecimal quantity;    // 挂单数量
    private BigDecimal limitPrice;  // 限价单的价格
    private BigDecimal frozenAmount; // 买单下单时冻结的金额；卖单和旧挂单为空
    private String status;          // 挂单状态（pending/executed/cancelled）
    private LocalDateTime createTime; // 挂单创建时间
    private LocalDateTime updateTime; // 挂单更新时间

    // Getter and Setter for pendingOrderId
    public Integer getPendingOrderId() {
        return pendingOrderId;
    }

    public void setPendingOrderId(Integer pendingOrderId) {
        this.pendingOrderId = pendingOrderId;
    }

    // Getter and Setter for userId
    public Integer getUserId() {
        return userId;
    }

    public void setUserId(Integer userId) {
        this.userId = userId;
    }

    // Getter and Setter for stockNumber
    public String getStockNumber() {
        return stockNumber;
    }

    public void setStockNumber(String stockNumber) {
        this.stockNumber = stockNumber;
    }

    // Getter and Setter for side
    public String getSide() {
        return side;
    }

    public void setSide(String side) {
        this.side = side;
    }

    // Getter and Setter for quantity
    public BigDecimal getQuantity() {
        return quantity;
    }

    public void setQuantity(BigDecimal quantity) {
        this.quantity = quantity;
    }

    // Getter and Setter for limitPrice
    public BigDecimal getLimitPrice() {
        return limitPrice;
    }

    public void setLimitPrice(BigDecimal limitPrice) {
        this.limitPrice = limitPrice;
    }

    // Getter and Setter for status
    public String getStatus() {
        return status;
    }

    public void setStatus(String status) {
        this.status = status;
    }

    public BigDecimal getFrozenAmount() {
        return frozenAmount;
    }

    public void setFrozenAmount(BigDecimal frozenAmount) {
        this.frozenAmount = frozenAmount;
    }

    // Getter and Setter for createTime
    public LocalDateTime getCreateTime() {
        return createTime;
    }

    public void setCreateTime(LocalDateTime createTime) {
        this.createTime = createTime;
    }

    // Getter and Setter for updateTime
    public LocalDateTime getUpdateTime() {
        return updateTime;
    }

    public void setUpdateTime(LocalDateTime updateTime) {
        this.updateTime = updateTime;
    }
}