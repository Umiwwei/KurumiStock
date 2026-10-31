package com.xinwei.kurumistock.model;

import lombok.Data;
/** 行情页旧接口的响应结构，字段沿用旧表；数据由 StockDataBaseService 从新表换算。 */
@Data
public class StockDataHistory {
    private String stockNumber ;
    private String getTime;
    private double openPrice;
    private double closePrice;
    private double highestPrice;
    private double lowestPrice;
    private int turnover;
    private double turnoverPrice;
    private double amplitude;
    private double priceAmplitude;
    private double priceChange;
    private double turnoverRate;
}
