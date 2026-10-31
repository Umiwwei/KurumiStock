package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.TradeRecord;
import org.apache.ibatis.annotations.*;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Mapper
public interface TradeRecordMapper {

    // 插入交易记录
    @Insert("INSERT INTO trade_records (user_id, symbol, order_type, trade_type, quantity, price, total_value, trade_time, status, remarks) " +
            "VALUES (#{userId}, #{symbol}, #{orderType}, #{tradeType}, #{quantity}, #{price}, #{totalValue}, #{tradeTime}, #{status}, #{remarks})")
    @Options(useGeneratedKeys = true, keyProperty = "tradeId", keyColumn = "trade_id")
    int insertTradeRecord(TradeRecord tradeRecord);

    // 限价单：记下成交记录对应的挂单，撮合、撤单时据此同步（V4 迁移）
    @Update("UPDATE trade_records SET pending_order_id = #{pendingOrderId} WHERE trade_id = #{tradeId}")
    int linkPendingOrder(@Param("tradeId") Integer tradeId, @Param("pendingOrderId") Integer pendingOrderId);

    // 挂单成交：成交价、金额、时间以撮合时为准。只改仍是 PENDING 的，重复调用不会覆盖
    // 成交时间由调用方传入（和挂单的 update_time 是同一个时间），不用 now()：now() 是事务开始的时间
    @Update("UPDATE trade_records SET status = 'EXECUTED', price = #{price}, total_value = #{totalValue}, trade_time = #{tradeTime} " +
            "WHERE pending_order_id = #{pendingOrderId} AND status = 'PENDING'")
    int markFilled(@Param("pendingOrderId") Integer pendingOrderId, @Param("price") BigDecimal price,
                   @Param("totalValue") BigDecimal totalValue, @Param("tradeTime") LocalDateTime tradeTime);

    // 挂单撤销或作废
    @Update("UPDATE trade_records SET status = 'CANCELLED' WHERE pending_order_id = #{pendingOrderId} AND status = 'PENDING'")
    int markCancelled(@Param("pendingOrderId") Integer pendingOrderId);

    // 更新交易记录
    @Update("UPDATE trade_records SET symbol=#{symbol}, order_type=#{orderType}, trade_type=#{tradeType}, quantity=#{quantity}, price=#{price}, " +
            "total_value=#{totalValue}, trade_time=#{tradeTime}, status=#{status}, remarks=#{remarks} WHERE trade_id=#{tradeId} AND user_id=#{userId}")
    int updateTradeRecord(TradeRecord tradeRecord);

    // 删除交易记录
    @Delete("DELETE FROM trade_records WHERE trade_id=#{tradeId} AND user_id=#{userId}")
    int deleteTradeRecord(@Param("tradeId") Integer tradeId, @Param("userId") Integer userId);


    // 获取用户所有的交易记录
    @Select("SELECT * FROM trade_records WHERE user_id=#{userId} ORDER BY trade_time DESC")
    @Results({
            @Result(column = "trade_id", property = "tradeId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "symbol", property = "symbol"),
            @Result(column = "order_type", property = "orderType"),
            @Result(column = "trade_type", property = "tradeType"),
            @Result(column = "quantity", property = "quantity"),
            @Result(column = "price", property = "price"),
            @Result(column = "total_value", property = "totalValue"),
            @Result(column = "trade_time", property = "tradeTime"),
            @Result(column = "status", property = "status"),
            @Result(column = "remarks", property = "remarks")
    })
    List<TradeRecord> findTradeRecordsByUserId(@Param("userId") Integer userId);

    // 获取单个交易记录
    @Select("SELECT * FROM trade_records WHERE trade_id=#{tradeId}")
    @Results({
            @Result(column = "trade_id", property = "tradeId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "symbol", property = "symbol"),
            @Result(column = "order_type", property = "orderType"),
            @Result(column = "trade_type", property = "tradeType"),
            @Result(column = "quantity", property = "quantity"),
            @Result(column = "price", property = "price"),
            @Result(column = "total_value", property = "totalValue"),
            @Result(column = "trade_time", property = "tradeTime"),
            @Result(column = "status", property = "status"),
            @Result(column = "remarks", property = "remarks")
    })
    TradeRecord findTradeRecordById(@Param("tradeId") Integer tradeId);
}
