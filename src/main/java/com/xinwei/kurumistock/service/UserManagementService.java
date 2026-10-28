package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserMapper;
import org.springframework.security.crypto.password.PasswordEncoder;

import com.xinwei.kurumistock.mapper.UserManagementMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.stereotype.Service;

import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.IOException;
import java.util.List;

@Service
public class UserManagementService {

    private final UserManagementMapper userManagementMapper;
    private final UserMapper userMapper;
    private final PasswordEncoder passwordEncoder;

    public UserManagementService(UserManagementMapper userManagementMapper, UserMapper userMapper,
                                 PasswordEncoder passwordEncoder) {
        this.userManagementMapper = userManagementMapper;
        this.userMapper = userMapper;
        this.passwordEncoder = passwordEncoder;
    }

    public List<User> getAllUsers() {
        return userManagementMapper.findAllUsers();
    }

    public User addUser(User user) {
        // 这里可以添加一些基础的参数验证
        if (user.getUsername() == null || user.getUsername().trim().isEmpty()) {
            throw new RuntimeException("Username cannot be empty");
        }

        if (user.getPassword() == null || user.getPassword().isEmpty()) {
            throw new RuntimeException("Password cannot be empty");
        }
        user.setPassword(passwordEncoder.encode(user.getPassword()));
        int result = userManagementMapper.insertUser(user);
        if (result <= 0) {
            throw new RuntimeException("Failed to add user");
        }
        return user;
    }

    public void deleteUser(Integer userId) {
        if (userId == null) {
            throw new RuntimeException("UserId cannot be null");
        }

        int result = userManagementMapper.deleteUser(userId);
        if (result <= 0) {
            throw new RuntimeException("User not found with id: " + userId);
        }
    }

    public User updateUser(Integer userId, User user) {
        if (userId == null || user == null) {
            throw new RuntimeException("UserId and user data cannot be null");
        }

        // 没填新密码时保留原密码；填了就重新加密
        if (user.getPassword() == null || user.getPassword().isEmpty()) {
            User existing = userMapper.findById(userId);
            if (existing == null) {
                throw new RuntimeException("User not found with id: " + userId);
            }
            user.setPassword(existing.getPassword());
        } else {
            user.setPassword(passwordEncoder.encode(user.getPassword()));
        }
        int result = userManagementMapper.updateUser(userId, user);
        if (result <= 0) {
            throw new RuntimeException("User not found with id: " + userId);
        }
        return user;
    }

    public String exportUsersToTxt() {
        List<User> users = getAllUsers();
        StringBuilder sb = new StringBuilder();
        sb.append("ID,Username,Email,Nickname,ResetToken,AvatarUrl\n");

        for (User user : users) {
            sb.append(String.format("%d,%s,%s,%s,%s,%s\n",
                    user.getUserId(),
                    user.getUsername(),
                    user.getEmail(),
                    user.getNickname(),
                    user.getResetToken(),
                    user.getAvatarUrl()));
        }

        try (BufferedWriter writer = new BufferedWriter(new FileWriter("users.txt"))) {
            writer.write(sb.toString());
            return "User data exported successfully to users.txt";
        } catch (IOException e) {
            e.printStackTrace();
            return "Failed to export user data: " + e.getMessage();
        }
    }
}