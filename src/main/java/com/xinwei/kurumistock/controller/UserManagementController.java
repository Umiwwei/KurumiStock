package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.service.UserManagementService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/user_management")
public class UserManagementController {

    @Autowired
    UserManagementService userManagementService;

    @GetMapping
    public List<User> getAllUsers() {
        return userManagementService.getAllUsers();
    }

    @PostMapping
    public String addUser(@RequestBody User user) {
        userManagementService.addUser(user);
        return "User added successfully!";
    }

    @DeleteMapping("/{userId}")
    public String deleteUser(@PathVariable Integer userId) {
        userManagementService.deleteUser(userId);
        return "User deleted successfully!";
    }

    @PutMapping("/{userId}")
    public String updateUser(@PathVariable Integer userId, @RequestBody User user) {
        userManagementService.updateUser(userId, user);
        return "User updated successfully!";
    }

    @GetMapping("/export")
    public String exportUsers() {
        return userManagementService.exportUsersToTxt();
    }
}

