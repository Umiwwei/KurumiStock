package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class ChatMessage {
    private int windowId;
    private int Id;
    private String sender;
    private String message;
    private String send_time;
}
