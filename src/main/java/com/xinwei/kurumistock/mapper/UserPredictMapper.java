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
            "AND time >= CURRENT_DATE - INTERVAL '1 day' " +
            "AND time < CURRENT_DATE")
    public UserPredict getUserPredict(String userId,String stockNumber,String time);

    @Delete("DELETE FROM user_predict " +
            "WHERE userId = #{userId} " +
            "AND stockNumber = #{stockNumber} " +
            "AND time >= CURRENT_DATE " +
            "AND time < CURRENT_DATE + INTERVAL '1 day'")
    public int deleteTodayRecords(int userId, String stockNumber);
    @Insert("INSERT INTO user_predict (stockNumber, userId, direction, time) " +
            "VALUES (#{stockNumber}, #{userId}, #{direction}, NOW())")
    public int insertUserPredict(String stockNumber, int userId, String direction);
}
