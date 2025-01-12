package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ChatFriendInfoMapper;
import com.xinwei.kurumistock.mapper.ChatMessageMapper;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import com.xinwei.kurumistock.model.ChatMessage;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class ChatService {
    @Autowired
    private ChatFriendInfoMapper chatFriendInfoMapper;
    @Autowired
    private ChatMessageMapper chatMessageMapper;

    public List<ChatFriendInfo> getFriendList(String userId) {
        return chatFriendInfoMapper.getFriendInfoByUserId(userId);
    }
    public List<ChatMessage> getWindowMessageByWindowId(String windowId) {
        return chatMessageMapper.getChatMessageByWindowId(windowId);
    }
    public void addMessage(ChatMessage chatMessage) {
    chatMessageMapper.insert(chatMessage);
    }
}
