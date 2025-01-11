package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class ChatFriendInfo {
     private int userId;
     private int friendId;
     private int windowId;
     private String friendNickName;
}
