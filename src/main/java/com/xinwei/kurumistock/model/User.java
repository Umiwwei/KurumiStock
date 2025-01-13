package com.xinwei.kurumistock.model;


import lombok.Data;

import java.time.LocalDateTime;

@Data
public class User {
    private Integer userId;
    private String username;
    private String email;
    private String password;
    private String nickname;
    private String avatarUrl;
    private String resetToken;
    private LocalDateTime resetTokenExpires;
    private LocalDateTime registerTime;
    private LocalDateTime lastLoginTime;
    private String status;
}