package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.User;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface UserManagementMapper {

    @Select("SELECT * FROM users")
    @Results({
            @Result(column = "user_id", property = "userId"),
            @Result(column = "username", property = "username"),
            @Result(column = "email", property = "email"),
            @Result(column = "password", property = "password"),
            @Result(column = "nickname", property = "nickname"),
            @Result(column = "avatar_url", property = "avatarUrl"),
            @Result(column = "reset_token", property = "resetToken")
    })
    List<User> findAllUsers();

    @Insert("INSERT INTO users(username, email, password, nickname, avatar_url, reset_token) " +
            "VALUES(#{username}, #{email}, #{password}, #{nickname}, #{avatarUrl}, #{resetToken})")
    @Options(useGeneratedKeys = true, keyProperty = "userId")
    int insertUser(User user);

    @Delete("DELETE FROM users WHERE user_id = #{userId}")
    int deleteUser(@Param("userId") Integer userId);

    @Update("UPDATE users SET " +
            "username = #{user.username}, " +
            "email = #{user.email}, " +
            "password = #{user.password}, " +
            "nickname = #{user.nickname}, " +
            "avatar_url = #{user.avatarUrl}, " +
            "reset_token = #{user.resetToken} " +
            "WHERE user_id = #{userId}")
    int updateUser(@Param("userId") Integer userId, @Param("user") User user);
}