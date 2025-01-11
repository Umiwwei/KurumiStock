package com.xinwei.kurumistock.model;

import lombok.Getter;
import lombok.Setter;

@Setter
@Getter
public class WxUser {
    // Getter 和 Setter 方法
    private Long user_id;
    private String username;
    private String password;
    private String email;
}
