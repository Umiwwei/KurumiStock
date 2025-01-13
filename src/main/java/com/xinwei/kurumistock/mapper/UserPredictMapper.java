package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.UserPredict;
import org.apache.ibatis.annotations.Delete;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

@Mapper
public interface UserPredictMapper {
    @Select("SELECT * FROM user_predict " +
            "WHERE userId = #{userId} " +
            "AND stockNumber = #{stockNumber} " +
            "AND time >= DATE_SUB(CURDATE(), INTERVAL 1 DAY) " +
            "AND time < CURDATE()")
    public UserPredict getUserPredict(String userId,String stockNumber,String time);

    @Delete("DELETE FROM user_predict " +
            "WHERE userId = #{userId} " +
            "AND stockNumber = #{stockNumber} " +
            "AND time >= CURDATE() " +
            "AND time < CURDATE() + INTERVAL 1 DAY")
    public int deleteTodayRecords(int userId, String stockNumber);
    @Insert("INSERT INTO user_predict (stockNumber, userId, direction, time) " +
            "VALUES (#{stockNumber}, #{userId}, #{direction}, NOW())")
    public int insertUserPredict(String stockNumber, int userId, String direction);
}
