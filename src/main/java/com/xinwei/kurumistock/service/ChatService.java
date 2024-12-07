package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ChatWindowMapper;
import com.xinwei.kurumistock.model.ChatWindow;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class ChatService {
    @Autowired
    ChatWindowMapper chatWindowMapper;
    public List<ChatWindow> getChatWindow() {return chatWindowMapper.findAllChatWindow();}
}
