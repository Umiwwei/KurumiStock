package com.xinwei.kurumistock.model;

import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.AllArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class User {
    private Integer userId;
    private String username;
    private String email;
    private String password;
    private String nickname;
    private String avatarUrl;
    private String resetToken;
}