package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserRoleMapper;
import com.xinwei.kurumistock.model.UserRoleMapping;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

// src/main/java/com/xinwei/kurumistock/service/UserRoleService.java
@Service
public class UserRoleService {

    @Autowired
    private UserRoleMapper userRoleMapper;

    public UserRoleMapping getUserRole(Integer userId) {
        return userRoleMapper.getUserRole(userId);
    }


    public UserRoleMapping updateUserRole(Integer userId, Integer roleId) {
        // 验证roleId是否合法
        if (roleId != 0 && roleId != 1) {
            throw new IllegalArgumentException("角色ID必须是0(用户)或1(管理员)");
        }

        UserRoleMapping existingRole = getUserRole(userId);
        if (existingRole == null) {
            // 如果不存在则插入
            UserRoleMapping newMapping = new UserRoleMapping();
            newMapping.setUserId(userId);
            newMapping.setRoleId(roleId);
            userRoleMapper.insertUserRole(newMapping);
            return newMapping;
        } else {
            // 如果存在则更新
            userRoleMapper.updateUserRole(userId, roleId);
            existingRole.setRoleId(roleId);
            return existingRole;
        }
    }

    public List<UserRoleMapping> getAllUserRoles() {
        return userRoleMapper.getAllUserRoles();
    }
    public void addUserRole(Integer userId, Integer roleId) {
        // 验证roleId是否合法（0或1）
        if (roleId != 0 && roleId != 1) {
            throw new IllegalArgumentException("Invalid role ID. Must be 0 or 1.");
        }

        // 检查是否已存在
        UserRoleMapping existing = userRoleMapper.getUserRole(userId);  // 改用getUserRole
        if (existing != null) {
            throw new IllegalArgumentException("User role mapping already exists.");
        }

        // 创建新的角色映射
        UserRoleMapping mapping = new UserRoleMapping();
        mapping.setUserId(userId);
        mapping.setRoleId(roleId);
        userRoleMapper.insertUserRole(mapping);  // 改用insertUserRole
    }

    public String exportToTxt() {
        List<UserRoleMapping> userRoles = getAllUserRoles();
        StringBuilder content = new StringBuilder();

        // 添加表头
        content.append("用户ID\t角色\n");

        // 添加数据行
        for (UserRoleMapping role : userRoles) {
            content.append(role.getUserId())
                    .append("\t")
                    .append(role.getRoleId() == 1 ? "管理员" : "用户")
                    .append("\n");
        }

        return content.toString();
    }

    public void deleteUserRole(Integer userId) {
        userRoleMapper.deleteUserRole(userId);
    }

    public boolean isAdmin(Integer userId) {
        UserRoleMapping mapping = getUserRole(userId);
        return mapping != null && mapping.getRoleId() == 1;
    }
}