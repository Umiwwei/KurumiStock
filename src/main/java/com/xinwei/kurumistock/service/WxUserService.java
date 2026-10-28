package com.xinwei.kurumistock.service;

import org.springframework.security.crypto.password.PasswordEncoder;

import com.xinwei.kurumistock.mapper.WxUserMapper;
import com.xinwei.kurumistock.model.WxUser;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

@Service
public class WxUserService {

    @Autowired
    private WxUserMapper userMapper;

    @Autowired
    private PasswordEncoder passwordEncoder;

    public WxUser getUserByUsername(String username) {
        return userMapper.findUserByUsername(username);
    }
    public boolean registerUser(String username, String password, String email){
        return userMapper.insertUser(username, passwordEncoder.encode(password), email);
    }

    public void updateLastLoginTime(String username) {
        userMapper.updateLastLoginTime(username);
    }
}
