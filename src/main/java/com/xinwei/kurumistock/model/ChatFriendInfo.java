package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("friend_window_info")
@Data
public class ChatFriendInfo {
     @TableId(type = IdType.AUTO)
     private int userId;
     private int friendId;
     private int messageWindow;
     private String friendNickName;
}
