package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("friend_window_message")
@Data
public class ChatMessage {
    @TableId(type = IdType.AUTO)
    private int windowId;
    private int Id;
    private String sender;
    private String message;
    private String sendTime;
}
