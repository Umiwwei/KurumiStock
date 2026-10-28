package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxUserPosition;
import org.apache.ibatis.annotations.*;

import java.util.List;
@Mapper
public interface WxUserPositionMapper {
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
    List<WxUserPosition> getPositionsByUserId(int userId);

    @Select("SELECT * FROM user_positions WHERE position_id = #{positionId}")
    @Results({
            @Result(column = "position_id", property = "positionId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "entry_price", property = "entryPrice"),
            @Result(column = "entry_time", property = "entryTime")
    })
    WxUserPosition getPositionById(int positionId);

    @Insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) " +
            "VALUES (#{userId}, #{symbol}, #{quantity}, #{entryPrice}, #{entryTime}, #{status})")
    int insertPosition(WxUserPosition userPosition);

    @Update("UPDATE user_positions SET symbol = #{symbol}, quantity = #{quantity}, entry_price = #{entryPrice}, entry_time = #{entryTime}, " +
            "status = #{status} WHERE position_id = #{positionId} AND user_id = #{userId}")
    int updatePosition(WxUserPosition userPosition);

    @Delete("DELETE FROM user_positions WHERE position_id = #{positionId} AND user_id = #{userId}")
    int deletePosition(@Param("positionId") int positionId, @Param("userId") int userId);
}
