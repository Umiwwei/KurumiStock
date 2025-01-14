package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import java.util.List;
@Service
public class UserService {

    @Autowired
    private UserMapper userMapper;

    public List<User> getAllUsers() {
        return userMapper.findAll();
    }

    public User getUserById(Integer userId) {
        return userMapper.findById(userId);
    }

    public List<User> getUsersByEmail(String email) {
        return userMapper.findByEmail(email);
    }

    public void createUser (User user) {
        userMapper.insert(user);
    }

    public List<User> getUsersByEmail(String email) {
        return userMapper.findByEmail(email);
    }
}
