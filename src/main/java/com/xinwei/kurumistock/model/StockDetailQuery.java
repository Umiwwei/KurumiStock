package com.xinwei.kurumistock.model;


import lombok.Data;

@Data
public class StockDetailQuery {
    private String stockNumber;
    private String stockName;
    private String exchangePlace;
    private String getTime;
    private double openPrice;
    private double closePrice;
    private double realPrice;

}
