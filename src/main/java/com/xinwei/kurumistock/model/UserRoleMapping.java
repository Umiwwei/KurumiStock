package com.xinwei.kurumistock.model;

import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.AllArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class UserRoleMapping {
    private Integer userId;
    private Integer roleId;

    // 直接通过 getter 方法获取角色名称
    public String getRoleName() {
        return roleId == 0 ? "用户" : "管理员";
    }
}