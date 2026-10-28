package com.xinwei.kurumistock.model;

import com.fasterxml.jackson.annotation.JsonProperty;


import com.baomidou.mybatisplus.annotation.TableName;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

@Data
@TableName("users")
@NoArgsConstructor
@AllArgsConstructor
public class User {
    private Integer userId;
    private String username;
    private String email;
    @JsonProperty(access = JsonProperty.Access.WRITE_ONLY)
    private String password;
    private String nickname;
    private String avatarUrl;
    @JsonProperty(access = JsonProperty.Access.WRITE_ONLY)
    private String resetToken;
    private LocalDateTime resetTokenExpires;
    private LocalDateTime registerTime;
    private LocalDateTime lastLoginTime;
    private String status;
}