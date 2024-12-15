package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.ChatWindow;
import com.xinwei.kurumistock.model.ServiceStaff;
import com.xinwei.kurumistock.service.ChatService;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/chat")
public class ChatController {
    @Autowired
    private ChatService chatService;
    /*聊天窗口的获取*/
    @RequestMapping("/get_chat_window")
    public List<ChatWindow> getChatWindow() {return chatService.getChatWindow();}
    /*根据userid获取用户能有的聊天窗口*/
    @RequestMapping("/get_chat_window/{userid}")
    public List<ChatWindow> getChatWindowByUserid(@PathVariable String userid) {return chatService.getChatWindowByUserId(userid);}
    /*获取客服信息*/
    @RequestMapping("/get_service_staff/{employee_number}")
    public List<ServiceStaff> getServiceStaffById(@PathVariable String employee_number){return chatService.getServiceStaffInfoById(employee_number);}
    /*发送信息*/
    @PostMapping("/add_message")
    public void addMessage(@RequestBody String body) {
        System.out.println(body);
        JSONObject json=new JSONObject(body);
        chatService.addMessage(json);
    }
    /*获取信息*/
    @RequestMapping("/get_window_message/{message_id}")
    public List<ChatMessage> getWindowMessage(@PathVariable String message_id) {
        return chatService.getChatMessageById(message_id);
    }
}
