package com.xinwei.wexin.service;

import com.xinwei.wexin.mapper.WxUserMapper;
import com.xinwei.wexin.model.WxUser;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

@Service
public class WxUserService {

    @Autowired
    private WxUserMapper userMapper;

    public WxUser validateLogin(String username, String password) {
        return userMapper.findUserByUsernameAndPassword(username, password);
    }
    public WxUser getUserByUsername(String username) {
        return userMapper.findUserByUsername(username);
    }
    public boolean registerUser(String username, String password, String email){
        return userMapper.insertUser(username,password,email);
    }

    public void updateLastLoginTime(String username) {
        userMapper.updateLastLoginTime(username);
    }
}
