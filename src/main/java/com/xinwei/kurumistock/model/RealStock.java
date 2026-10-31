package com.xinwei.kurumistock.model;

import lombok.Data;

/** 行情页旧接口的响应结构，字段沿用旧表；数据由 StockDataBaseService 从新表换算。 */
@Data
public class RealStock {
    private String stockNumber;
    private String getTime;
    private double newPrice;
    private int buyVol;
    private int sellVol;
    private double turnoverRate;
    // 新增获取价格的方法
    public double getPrice() {
        return newPrice;
    }
}
