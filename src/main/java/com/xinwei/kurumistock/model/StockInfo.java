package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("stock_info")
@Data
public class StockInfo {
    @TableId(type = IdType.AUTO)
    private String stockNumber;
    private String stockName;
    private String exchangePlace;

}
