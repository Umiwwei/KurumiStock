package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.UserPosition;

import org.apache.ibatis.annotations.*;

import java.math.BigDecimal;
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

    // 交易结算（买入）：加到已有持仓上，成本价按数量加权平均；没有持仓时返回 0，由调用方插入新持仓
    @Update("UPDATE user_positions SET " +
            "entry_price = ROUND((COALESCE(entry_price, 0) * COALESCE(quantity, 0) + #{price} * #{quantity}) / (COALESCE(quantity, 0) + #{quantity}), 3), " +
            "quantity = COALESCE(quantity, 0) + #{quantity} " +
            "WHERE position_id = (SELECT position_id FROM user_positions WHERE user_id = #{userId} AND symbol = #{symbol} " +
            "ORDER BY position_id LIMIT 1)")
    int addToPosition(@Param("userId") int userId, @Param("symbol") String symbol,
                      @Param("quantity") BigDecimal quantity, @Param("price") BigDecimal price);

    // 交易结算（卖出）：从一笔数量足够的持仓里扣减；持仓不足时返回 0。
    // 子查询加锁、外层再判断一次数量，并发卖出时不会扣成负数
    @Update("UPDATE user_positions SET quantity = quantity - #{quantity} " +
            "WHERE position_id = (SELECT position_id FROM user_positions WHERE user_id = #{userId} AND symbol = #{symbol} " +
            "AND quantity >= #{quantity} ORDER BY position_id LIMIT 1 FOR UPDATE) AND quantity >= #{quantity}")
    int reducePosition(@Param("userId") int userId, @Param("symbol") String symbol, @Param("quantity") BigDecimal quantity);

    // 删除卖光的持仓
    @Delete("DELETE FROM user_positions WHERE user_id = #{userId} AND symbol = #{symbol} AND quantity <= 0")
    int deleteEmptyPositions(@Param("userId") int userId, @Param("symbol") String symbol);
}
