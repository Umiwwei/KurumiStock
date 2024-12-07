package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ChatWindowMapper;
import com.xinwei.kurumistock.mapper.ServiceStaffMapper;
import com.xinwei.kurumistock.model.ChatWindow;
import com.xinwei.kurumistock.model.ServiceStaff;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class ChatService {
    @Autowired
    ChatWindowMapper chatWindowMapper;
    @Autowired
    ServiceStaffMapper serviceStaffMapper;
    public List<ChatWindow> getChatWindow() {return chatWindowMapper.findAllChatWindow();}
    public List<ChatWindow> getChatWindowByUserId(String userId) {return chatWindowMapper.findChatWindowByUserId(userId);}
    public List<ServiceStaff> getServiceStaffInfoById(String id) {return serviceStaffMapper.findServiceStaffById(id);}
}
