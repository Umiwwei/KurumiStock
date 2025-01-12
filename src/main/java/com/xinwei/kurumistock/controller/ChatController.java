package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.mapper.ChatFriendCheckMapper;
import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import com.xinwei.kurumistock.model.ServiceStaff;
import com.xinwei.kurumistock.model.friendCheck;
import com.xinwei.kurumistock.service.ChatService;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/chat")
public class ChatController {
    @Autowired
    private ChatService chatService;
    @Autowired
    private ChatFriendCheckMapper chatFriendCheckMapper;

    @RequestMapping("/get_friend_list/{userId}")
    public ResponseEntity<List<ChatFriendInfo>> getFriendList(@PathVariable String userId){
        return ResponseEntity.ok(chatService.getFriendList(userId));
    }
    @RequestMapping("/get_window_message/{windowId}")
    public ResponseEntity<List<ChatMessage>> getWindowMessage(@PathVariable String windowId){
        return ResponseEntity.ok(chatService.getWindowMessageByWindowId(windowId));
    }
    @RequestMapping("/add_message")
    public ResponseEntity<String> addMessage(@RequestBody ChatMessage chatMessage){
        chatService.addMessage(chatMessage);
        return ResponseEntity.ok("ok");
    }
    @RequestMapping("/modify_nickName")
    public ResponseEntity<String> modifyNickName(@RequestBody ChatFriendInfo body){

        chatService.modifyNickName(body);
        return ResponseEntity.ok("ok");
    }
    @RequestMapping("/delete_friend")
    public ResponseEntity<String> deleteFriend(@RequestBody ChatFriendInfo body){
        System.out.println(body.getFriendId());
        chatService.deleteFriend(body);
        return ResponseEntity.ok("ok");
    }
    @RequestMapping("/add_friend")
    public ResponseEntity<String> addFriend(@RequestBody friendCheck body){
        chatFriendCheckMapper.addCheck(body.getFriendId(),body.getUserId());
    return ResponseEntity.ok("ok");
    }
}
