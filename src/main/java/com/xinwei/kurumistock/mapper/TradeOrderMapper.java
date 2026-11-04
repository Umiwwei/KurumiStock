package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.TradeOrder;
import org.apache.ibatis.annotations.*;

import java.math.BigDecimal;
import java.util.List;

@Mapper
public interface TradeOrderMapper {

    // 查询所有挂单
    @Select("SELECT * FROM trade_orders WHERE status = 'PENDING'")
    List<TradeOrder> findAllPendingOrders();

    // 根据用户ID查询挂单
    @Select("SELECT * FROM trade_orders WHERE user_id = #{userId} AND status = 'PENDING'")
    List<TradeOrder> findPendingOrdersByUserId(Integer userId);

    // 查询特定订单
    @Select("SELECT * FROM trade_orders WHERE order_id = #{orderId}")
    TradeOrder findByOrderId(Integer orderId);

    // 插入新的订单
    @Insert("INSERT INTO trade_orders (user_id, symbol, order_type, side, quantity, price, status, create_time, limit_price, idempotency_key) " +
            "VALUES (#{userId}, #{symbol}, #{orderType}, #{side}, #{quantity}, #{price}, #{status}, NOW(), #{limitPrice}, #{idempotencyKey})")
    @Options(useGeneratedKeys = true, keyProperty = "orderId", keyColumn = "order_id")
    int insert(TradeOrder tradeOrder);

    // 更新订单状态
    @Update("UPDATE trade_orders SET status = #{status} WHERE order_id = #{orderId}")
    void updateStatus(Integer orderId, String status);

    // 限价单：记下订单对应的挂单，撮合、撤单时据此同步（V4 迁移）
    @Update("UPDATE trade_orders SET pending_order_id = #{pendingOrderId} WHERE order_id = #{orderId}")
    int linkPendingOrder(@Param("orderId") Integer orderId, @Param("pendingOrderId") Integer pendingOrderId);

    // 挂单成交：写入实际成交价。只改仍是 PENDING 的
    @Update("UPDATE trade_orders SET status = 'EXECUTED', price = #{price} " +
            "WHERE pending_order_id = #{pendingOrderId} AND status = 'PENDING'")
    int markFilled(@Param("pendingOrderId") Integer pendingOrderId, @Param("price") BigDecimal price);

    // 挂单撤销或作废
    @Update("UPDATE trade_orders SET status = 'CANCELLED' WHERE pending_order_id = #{pendingOrderId} AND status = 'PENDING'")
    int markCancelled(@Param("pendingOrderId") Integer pendingOrderId);

    // 删除订单
    @Delete("DELETE FROM trade_orders WHERE order_id = #{orderId}")
    void deleteByOrderId(Integer orderId);
}
