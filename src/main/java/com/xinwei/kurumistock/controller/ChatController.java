package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import com.xinwei.kurumistock.model.ServiceStaff;
import com.xinwei.kurumistock.service.ChatService;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/chat")
public class ChatController {
    @Autowired
    private ChatService chatService;

}
