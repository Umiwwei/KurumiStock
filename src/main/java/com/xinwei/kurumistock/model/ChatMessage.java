package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
@TableName("friend_window_message")
@Data
public class ChatMessage {
    private int windowId;
    @TableId(value = "id", type = IdType.AUTO)
    private int Id;
    private String sender;
    private String message;
    private String sendTime;
}
