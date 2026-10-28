package com.xinwei.kurumistock.mapper;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.User;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import java.util.List;
@Mapper
public interface UserMapper extends BaseMapper<User> {
    @Select("SELECT * FROM users")
    List<User> findAll();
    @Select("SELECT * FROM users WHERE user_id = #{userId}")
    User findById(Integer userId);
    @Insert("INSERT INTO users (username, email, password) VALUES (#{username}, #{email}, #{password})")
    public int insert(User user);
    @Select("SELECT * FROM users where email=#{email}")
    User findByEmail(String email);

    @Select("SELECT * FROM users WHERE username = #{username}")
    User findByUsername(String username);
}