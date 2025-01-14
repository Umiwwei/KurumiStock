package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.UserRoleMapping;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface UserRoleMapper {
    @Select("SELECT * FROM user_role_mapping")
    List<UserRoleMapping> getAllUserRoles();

    @Select("SELECT * FROM user_role_mapping WHERE user_id = #{userId}")
    UserRoleMapping getUserRole(@Param("userId") Integer userId);  // 之前叫selectByUserId，需要改名匹配service

    @Insert("INSERT INTO user_role_mapping(user_id, role_id) VALUES(#{userId}, #{roleId})")
    void insertUserRole(UserRoleMapping userRoleMapping);  // 之前叫insert，需要改名匹配service

    @Update("UPDATE user_role_mapping SET role_id = #{roleId} WHERE user_id = #{userId}")
    void updateUserRole(@Param("userId") Integer userId, @Param("roleId") Integer roleId);

    @Delete("DELETE FROM user_role_mapping WHERE user_id = #{userId}")
    void deleteUserRole(@Param("userId") Integer userId);  // 新增这个方法以匹配service
}