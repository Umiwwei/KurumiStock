package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserManagementMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.IOException;
import java.util.List;

@Service
public class UserManagementService {

    @Autowired
    private UserManagementMapper userManagementMapper;

    public List<User> getAllUsers() {
        return userManagementMapper.findAllUsers();
    }

    public void addUser(User user) {
        userManagementMapper.insertUser(user);
    }

    public void deleteUser(Integer userId) {
        userManagementMapper.deleteUser(userId);
    }

    public void updateUser(Integer userId, User user) {
        userManagementMapper.updateUser(userId, user);
    }

    public String exportUsersToTxt() {
        List<User> users = getAllUsers();
        StringBuilder sb = new StringBuilder();
        for (User user : users) {
            sb.append(user.getUserId()).append(", ")
                    .append(user.getUsername()).append(", ")
                    .append(user.getEmail()).append(", ")
                    .append(user.getNickname()).append(", ")
                    .append(user.getResetToken()).append(", ")
                    .append(user.getAvatarUrl()).append("\n");
        }

        try (BufferedWriter writer = new BufferedWriter(new FileWriter("users.txt"))) {
            writer.write(sb.toString());
        } catch (IOException e) {
            e.printStackTrace();
            return "Error exporting user data.";
        }
        return "User data exported to users.txt";
    }
}
