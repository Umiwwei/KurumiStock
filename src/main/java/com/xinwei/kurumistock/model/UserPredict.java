package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("user_predict")
@Data
@UserOwned
public class UserPredict {
    private int userId;
    private String stockNumber;
    private String direction;
    private String time;
}
