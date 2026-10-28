package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.mapper.ChatFriendCheckMapper;
import com.xinwei.kurumistock.mapper.ChatFriendInfoMapper;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.FriendCheck;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.ChatService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/chat")
public class ChatController {
    @Autowired
    private ChatService chatService;
    @Autowired
    private ChatFriendCheckMapper chatFriendCheckMapper;
    @Autowired
    private ChatFriendInfoMapper chatFriendInfoMapper;

    @RequestMapping("/get_friend_list/{userId}")
    public ResponseEntity<List<ChatFriendInfo>> getFriendList(@PathVariable String userId){
        return ResponseEntity.ok(chatService.getFriendList(userId));
    }
    @RequestMapping("/get_window_message/{windowId}")
    public ResponseEntity<List<ChatMessage>> getWindowMessage(@PathVariable String windowId){
        requireWindowMember(windowId);
        return ResponseEntity.ok(chatService.getWindowMessageByWindowId(windowId));
    }
    @RequestMapping("/add_message")
    public ResponseEntity<String> addMessage(@RequestBody ChatMessage chatMessage){
        requireWindowMember(String.valueOf(chatMessage.getWindowId()));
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
    public ResponseEntity<String> addFriend(@RequestBody FriendCheck body){
        CurrentUser.checkOwner(body.getUserId());
        chatFriendCheckMapper.addCheck(body.getFriendId(),body.getUserId());
    return ResponseEntity.ok("ok");
    }
    @RequestMapping("/get_unchecked")
    public ResponseEntity<List<FriendCheck>> getUnchecked(@RequestParam String userId){
        System.out.println(userId);
        return ResponseEntity.ok(chatFriendCheckMapper.getCheckList(userId));
    }
    @RequestMapping("/ack_check")
    public ResponseEntity<String> ackCheck(@RequestBody FriendCheck friendCheck){
        System.out.println(friendCheck.getFriendId());
        System.out.println(friendCheck.getUserId());
        CurrentUser.checkOwner(friendCheck.getFriendId());
        chatFriendCheckMapper.ackCheck(friendCheck.getUserId(),friendCheck.getFriendId());
        int messageWindow=chatFriendInfoMapper.getMaxWindow()+1;
        chatFriendInfoMapper.makeFriend(friendCheck.getUserId(),friendCheck.getFriendId(),messageWindow);
        chatFriendInfoMapper.makeFriend(friendCheck.getFriendId(),friendCheck.getUserId(),messageWindow);
        return ResponseEntity.ok("ok");
    }
    @RequestMapping("/refuse_check")
    public ResponseEntity<String> refuseCheck(@RequestBody FriendCheck friendCheck){
        System.out.println(friendCheck.getFriendId());
        CurrentUser.checkOwner(friendCheck.getFriendId());
        chatFriendCheckMapper.deleteCheck(friendCheck.getUserId(),friendCheck.getFriendId());
        return ResponseEntity.ok("ok");
    }

    /** 只有会话双方（和管理员）能读写这个聊天窗口，否则 404。 */
    private void requireWindowMember(String windowId) {
        boolean member;
        try {
            member = chatFriendInfoMapper.isWindowMember(Integer.parseInt(windowId), CurrentUser.id());
        } catch (NumberFormatException e) {
            member = false;
        }
        if (!member && !CurrentUser.isAdmin()) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "会话不存在");
        }
    }
}
