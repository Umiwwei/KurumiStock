package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ChatMessageMapper;
import com.xinwei.kurumistock.mapper.ChatWindowMapper;
import com.xinwei.kurumistock.mapper.ServiceStaffMapper;
import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.ChatWindow;
import com.xinwei.kurumistock.model.ServiceStaff;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class ChatService {
    @Autowired
    ChatWindowMapper chatWindowMapper;
    @Autowired
    ServiceStaffMapper serviceStaffMapper;
    @Autowired
    ChatMessageMapper chatMessageMapper;
    /*获取聊天窗口*/
    public List<ChatWindow> getChatWindow() {return chatWindowMapper.findAllChatWindow();}
    /*根据userid获取聊天窗口*/
    public List<ChatWindow> getChatWindowByUserId(String userId) {
        return chatWindowMapper.findChatWindowByUserId(userId);}
    public List<ServiceStaff> getServiceStaffInfoById(String id) {return serviceStaffMapper.findServiceStaffById(id);}
    public void addMessage(JSONObject json) {
        ChatMessage chatMessage = new ChatMessage();
        System.out.println("json"+json.toString());
        if(json.has("message_id")){
            chatMessage.setMessage_id(json.getInt("message_id"));
        }
        if(json.has("sender")){
            chatMessage.setSender(json.getString("sender"));
            System.out.println("设置sender");
        }
        if(json.has("send_time")){
            chatMessage.setSend_time(json.getString("send_time"));
            System.out.println("设置send_time");
        }
        if(json.has("id")){
            chatMessage.setId(json.getInt("id"));
        }
        if(json.has("text")){
            chatMessage.setMessage(json.getString("text"));
        }
        System.out.println(chatMessage.toString());
        chatMessageMapper.insert(chatMessage);
    }
    public List<ChatMessage> getChatMessageById(String id) {
        return chatMessageMapper.findByMessage(id);
    }
}
