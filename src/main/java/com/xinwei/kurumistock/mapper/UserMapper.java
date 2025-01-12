package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.User;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import java.util.List;
@Mapper
public interface UserMapper {
    @Select("SELECT * FROM users")
    List<User> findAll();
    @Select("SELECT * FROM users WHERE user_id = #{userId}")
    User findById(Integer userId);
    @Insert("INSERT INTO users (username, email, password) VALUES (#{username}, #{email}, #{password})")
    void insert(User user);
    @Select("SELECT * FROM users WHERE email = #{email}")
    List<User> findByEmail(String email);
}