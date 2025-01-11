package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class ChatMessage {
    int message_id;
    int id;
    String sender;
    String message;
    String send_time;
    @Override
    public String toString() {
        return "ChatMessage{" +
                "message_id='" + message_id + '\'' +
                ", sender='" + sender + '\'' +
                ", message='" + message + '\'' +
                ", send_time='" + send_time + '\'' +
                '}';
    }
}
