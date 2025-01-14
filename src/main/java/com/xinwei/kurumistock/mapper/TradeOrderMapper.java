package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.TradeOrder;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface TradeOrderMapper {

    // 查询所有挂单
    @Select("SELECT * FROM trade_orders WHERE status = 'pending'")
    List<TradeOrder> findAllPendingOrders();

    // 根据用户ID查询挂单
    @Select("SELECT * FROM trade_orders WHERE user_id = #{userId} AND status = 'pending'")
    List<TradeOrder> findPendingOrdersByUserId(Integer userId);

    // 查询特定订单
    @Select("SELECT * FROM trade_orders WHERE order_id = #{orderId}")
    TradeOrder findByOrderId(Integer orderId);

    // 插入新的订单
    @Insert("INSERT INTO trade_orders (user_id, symbol, order_type, side, quantity, price, status, create_time, limit_price) " +
            "VALUES (#{userId}, #{symbol}, #{orderType}, #{side}, #{quantity}, #{price}, #{status}, NOW(), #{limitPrice})")
    @SelectKey(statement = "SELECT LAST_INSERT_ID()", keyProperty = "orderId", before = false, resultType = Integer.class)
    Integer insert(TradeOrder tradeOrder);

    // 更新订单状态
    @Update("UPDATE trade_orders SET status = #{status} WHERE order_id = #{orderId}")
    void updateStatus(Integer orderId, String status);

    // 删除订单
    @Delete("DELETE FROM trade_orders WHERE order_id = #{orderId}")
    void deleteByOrderId(Integer orderId);
}
