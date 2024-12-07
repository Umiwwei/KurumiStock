package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ChatWindow;
import com.xinwei.kurumistock.model.ServiceStaff;
import com.xinwei.kurumistock.service.ChatService;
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
    @RequestMapping("/get_chat_window")
    public List<ChatWindow> getChatWindow() {return chatService.getChatWindow();}
    @RequestMapping("/get_chat_window/{userid}")
    public List<ChatWindow> getChatWindowByUserid(@PathVariable String userid) {return chatService.getChatWindowByUserId(userid);}
    @RequestMapping("/get_service_staff/{employee_number}")
    public List<ServiceStaff> getServiceStaffById(@PathVariable String employee_number){return chatService.getServiceStaffInfoById(employee_number);}

}
