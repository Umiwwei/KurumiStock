package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.service.UserManagementService;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/api/v1/user-management")
public class UserManagementController {

    private final UserManagementService userManagementService;

    public UserManagementController(UserManagementService userManagementService) {
        this.userManagementService = userManagementService;
    }

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping
    public ResponseEntity<List<User>> getAllUsers() {
        return ResponseEntity.ok(userManagementService.getAllUsers());
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping
    public ResponseEntity<User> addUser(@RequestBody User user) {
        return ResponseEntity.ok(userManagementService.addUser(user));
    }

    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/{userId}")
    public ResponseEntity<Void> deleteUser(@PathVariable Integer userId) {
        userManagementService.deleteUser(userId);
        return ResponseEntity.noContent().build();
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/{userId}")
    public ResponseEntity<User> updateUser(@PathVariable Integer userId, @RequestBody User user) {
        return ResponseEntity.ok(userManagementService.updateUser(userId, user));
    }

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/export")
    public ResponseEntity<byte[]> exportUsers() {
        List<User> users = userManagementService.getAllUsers();
        StringBuilder txtOutput = new StringBuilder();

        // 添加用户数据
        for (User user : users) {
            txtOutput.append("User ID: ").append(user.getUserId()).append("\n")
                    .append("Username: ").append(user.getUsername()).append("\n")
                    .append("Email: ").append(user.getEmail()).append("\n")
                    .append("Password: ").append(user.getPassword()).append("\n")
                    .append("Nickname: ").append(user.getNickname()).append("\n")
                    .append("Avatar URL: ").append(user.getAvatarUrl()).append("\n")
                    .append("Reset Token: ").append(user.getResetToken()).append("\n")
                    .append("----------\n"); // 分隔每个用户
        }

        // 设置响应头
        byte[] output = txtOutput.toString().getBytes();
        return ResponseEntity.ok()
                .header("Content-Disposition", "attachment; filename=users.txt")
                .header("Content-Type", "text/plain")
                .body(output);
    }
}