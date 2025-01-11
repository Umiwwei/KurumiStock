package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxUser;
import org.apache.ibatis.annotations.*;
import org.mybatis.spring.annotation.MapperScan;

@Mapper
@MapperScan("com.xinwei.kurumistock.mapper")
public interface WxUserMapper {
    // 根据用户名和密码查询用户
    @Select("SELECT * FROM users WHERE username = #{username} AND password = #{password}")
    WxUser findUserByUsernameAndPassword(@Param("username") String username, @Param("password") String password);

    // 更新用户的最后登录时间
    @Update("UPDATE users SET last_login_time = NOW() WHERE username = #{username}")
    void updateLastLoginTime(@Param("username") String username);
    //根据账号查询账户
    @Select("SELECT * FROM users WHERE username = #{username}")
    WxUser findUserByUsername(@Param("username") String username);
    //添加账号
    @Insert("INSERT INTO users (username, password, email) VALUES (#{username}, #{password}, #{email})")
    boolean insertUser(@Param("username") String username, @Param("password") String password, @Param("email") String email);
}
