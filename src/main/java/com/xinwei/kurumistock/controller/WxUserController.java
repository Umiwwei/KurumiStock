package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.security.AuthController;
import com.xinwei.kurumistock.security.AuthService;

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

    @Autowired
    private AuthService authService;

    // 与网页端 /login 返回相同的令牌；旧版只返回 userId，小程序需要改为保存 api_token
    @PostMapping("/login")
    public AuthController.LoginResponse login(@RequestBody WxUser loginUser) {
        return authService.loginByUsername(loginUser.getUsername(), loginUser.getPassword());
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
