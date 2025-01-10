package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("stock_data_history")
@Data
public class StockDataHistory {
    @TableId(type = IdType.AUTO)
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
