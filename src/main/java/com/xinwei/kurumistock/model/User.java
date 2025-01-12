package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("users")
public class User {
    @TableId(type = IdType.AUTO)
    private Integer userId;
    private String username;
    private String email;
    private String password;
    private String nickname;
    private String avatarUrl;
    private UserStatus status;
    private LocalDateTime registerTime;
    private LocalDateTime lastLoginTime;

    public enum UserStatus {
        ACTIVE, BLOCKED, DELETED
    }
}