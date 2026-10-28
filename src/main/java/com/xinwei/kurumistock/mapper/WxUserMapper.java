package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxUser;
import org.apache.ibatis.annotations.*;
import org.mybatis.spring.annotation.MapperScan;

@Mapper
@MapperScan("com.xinwei.kurumistock.mapper")
public interface WxUserMapper {

    // 更新用户的最后登录时间
    @Update("UPDATE users SET last_login_time = NOW() WHERE username = #{username}")
    void updateLastLoginTime(@Param("username") String username);
    //根据账号查询账户
    // WxUser 的字段名是 user_id，开启下划线转驼峰后不会自动映射，需要显式声明
    @Select("SELECT * FROM users WHERE username = #{username}")
    @Results(@Result(column = "user_id", property = "user_id"))
    WxUser findUserByUsername(@Param("username") String username);
    //添加账号
    @Insert("INSERT INTO users (username, password, email) VALUES (#{username}, #{password}, #{email})")
    boolean insertUser(@Param("username") String username, @Param("password") String password, @Param("email") String email);
}
