package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

@Data
@TableName("stock_data_realtime")
public class RealStock {
    @TableId(type = IdType.AUTO)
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
