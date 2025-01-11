package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxUser;
import com.xinwei.kurumistock.service.WxUserService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/wx/users")
public class WxUserController {

    @Autowired
    private WxUserService userService;

    @PostMapping("/login")
    public Long login(@RequestBody WxUser loginUser) {
        WxUser user = userService.validateLogin(loginUser.getUsername(), loginUser.getPassword());
        if (user != null) {
            userService.updateLastLoginTime(loginUser.getUsername());
            WxUser current=userService.getUserByUsername(loginUser.getUsername());
            return current.getUser_id();  // 登录成功
        } else {
            return (long) -1;  // 登录失败
        }
    }
    @PostMapping("/register")
    public boolean register(@RequestBody WxUser registerUser) {
        WxUser user = userService.getUserByUsername(registerUser.getUsername());
        if (user != null) {
            return false;//用户已存在
        }else{
            return userService.registerUser(registerUser.getUsername(),registerUser.getPassword(),registerUser.getEmail());
        }
    }
}
