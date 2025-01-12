package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@Data
@TableName("users")
public class User {
    private Integer userId;
    private String username;
    private String email;
    private String password;
}
