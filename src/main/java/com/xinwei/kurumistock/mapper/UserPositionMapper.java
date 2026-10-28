package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.UserPosition;

import org.apache.ibatis.annotations.*;
import java.util.List;
@Mapper
public interface UserPositionMapper {

    @Select("SELECT * FROM user_positions WHERE user_id = #{userId}")
    @Results({
            @Result(column = "position_id", property = "positionId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "symbol", property = "symbol"),
            @Result(column = "quantity", property = "quantity"),
            @Result(column = "entry_price", property = "entryPrice"),
            @Result(column = "entry_time", property = "entryTime"),
            @Result(column = "status", property = "status")
    })
    List<UserPosition> getPositionsByUserId(int userId);

    @Select("SELECT * FROM user_positions WHERE position_id = #{positionId}")
    @Results({
            @Result(column = "position_id", property = "positionId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "symbol", property = "symbol"),
            @Result(column = "quantity", property = "quantity"),
            @Result(column = "entry_price", property = "entryPrice"),
            @Result(column = "entry_time", property = "entryTime"),
            @Result(column = "status", property = "status")
    })
    UserPosition getPositionById(int positionId);

    @Insert("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) " +
            "VALUES (#{userId}, #{symbol}, #{quantity}, #{entryPrice}, #{entryTime}, #{status})")
    int insertPosition(UserPosition userPosition);

    @Update("UPDATE user_positions SET symbol = #{symbol}, quantity = #{quantity}, entry_price = #{entryPrice}, entry_time = #{entryTime}, " +
            "status = #{status} WHERE position_id = #{positionId} AND user_id = #{userId}")
    int updatePosition(UserPosition userPosition);

    @Delete("DELETE FROM user_positions WHERE position_id = #{positionId} AND user_id = #{userId}")
    int deletePosition(@Param("positionId") int positionId, @Param("userId") int userId);

    // 获取用户的某个股票的持仓
    @Select("SELECT * FROM user_positions WHERE user_id = #{userId} AND symbol = #{stockNumber}")
    List<UserPosition> getPositionsByUserIdAndStockNumber(@Param("userId") int userId, @Param("stockNumber") String stockNumber);
}
