package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

@Data
@TableName("friend_check")
public class FriendCheck {
    private int userId;
    private int friendId;
    private String checkStatue;
    private int id;
}
