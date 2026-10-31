package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserRoleMapping;
import com.xinwei.kurumistock.service.UserRoleService;
import jakarta.annotation.Resource;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.util.List;

// src/main/java/com/xinwei/kurumistock/controller/UserRoleController.java
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/api/v1/user-role")
public class UserRoleController {

    private final UserRoleService userRoleService;

    public UserRoleController(UserRoleService userRoleService) {
        this.userRoleService = userRoleService;
    }

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/user/{userId}")
    public ResponseEntity<UserRoleMapping> getUserRole(@PathVariable Integer userId) {
        return ResponseEntity.ok(userRoleService.getUserRole(userId));
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/user/{userId}")
    public ResponseEntity<UserRoleMapping> updateUserRole(
            @PathVariable Integer userId,
            @RequestParam Integer roleId) {
        return ResponseEntity.ok(userRoleService.updateUserRole(userId, roleId));
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping("/add")
    public ResponseEntity<?> addUserRole(
            @RequestParam Integer userId,
            @RequestParam Integer roleId) {
        try {
            userRoleService.addUserRole(userId, roleId);
            return ResponseEntity.ok().build();
        } catch (IllegalArgumentException e) {
            return ResponseEntity.badRequest().body(e.getMessage());
        }
    }

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/export")
    public ResponseEntity<Resource> exportUserRoles() {
        try {
            // 获取导出的文本内容
            String content = userRoleService.exportToTxt();

            // 创建文本资源
            ByteArrayResource resource = new ByteArrayResource(content.getBytes(StandardCharsets.UTF_8));

            // 设置响应头
            return ResponseEntity.ok()
                    .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=user_roles.txt")
                    .contentType(MediaType.TEXT_PLAIN)
                    .body((Resource) resource);
        } catch (Exception e) {
            return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR).build();
        }
    }

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/all")
    public ResponseEntity<List<UserRoleMapping>> getAllUserRoles() {
        return ResponseEntity.ok(userRoleService.getAllUserRoles());
    }
}