package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("user_predict")
@Data
public class UserPredict {
    private int userId;
    private String stockNumber;
    private String direction;
    private String time;
}
