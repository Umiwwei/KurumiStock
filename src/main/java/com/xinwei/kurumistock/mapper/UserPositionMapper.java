package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.UserPosition;

import org.apache.ibatis.annotations.*;
import java.util.List;
@Mapper
public interface UserPositionMapper {
    @Select("SELECT * FROM user_positions WHERE user_id = #{userId}")
    @Results({
            @Result(column = "position_id", property = "positionId"),   // 映射 database position_id 到 UserPosition 的 positionId
            @Result(column = "user_id", property = "userId"),
            @Result(column = "symbol", property = "symbol"),
            @Result(column = "quantity", property = "quantity"),
            @Result(column = "entry_price", property = "entryPrice"),
            @Result(column = "entry_time", property = "entryTime"),
            @Result(column = "status", property = "status")
    })
    List<UserPosition> getPositionsByUserId(int userId);

    @Insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) " +
            "VALUES (#{userId}, #{symbol}, #{quantity}, #{entryPrice}, #{entryTime}, #{status})")
    int insertPosition(UserPosition userPosition);

    @Update("UPDATE user_positions SET symbol = #{symbol}, quantity = #{quantity}, entry_price = #{entryPrice}, entry_time = #{entryTime}, " +
            "status = #{status} WHERE position_id = #{positionId}")
    int updatePosition(UserPosition userPosition);

    @Delete("DELETE FROM user_positions WHERE position_id = #{positionId}")
    int deletePosition(int positionId);
}
