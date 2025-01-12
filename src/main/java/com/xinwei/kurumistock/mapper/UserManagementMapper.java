package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.User;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface UserManagementMapper {

    @Select("SELECT * FROM users")
    List<User> findAllUsers();

    @Insert("INSERT INTO users(username, email, password, nickname) VALUES(#{username}, #{email}, #{password}, #{nickname})")
    void insertUser(User user);

    @Delete("DELETE FROM users WHERE user_id = #{userId}")
    void deleteUser(Integer userId);

    @Update("UPDATE users SET username = #{username}, email = #{email}, password = #{password}, nickname = #{nickname} WHERE user_id = #{userId}")
    void updateUser(Integer userId, User user);
}

