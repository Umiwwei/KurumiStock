package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.PendingOrder;
import org.apache.ibatis.annotations.*;

import java.time.LocalDateTime;
import java.util.List;

@Mapper
public interface PendingOrderMapper {

    // 插入挂单
    @Insert("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status, create_time) " +
            "VALUES (#{userId}, #{stockNumber}, #{side}, #{quantity}, #{limitPrice}, #{status}, #{createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "pendingOrderId")
    void insertPendingOrder(PendingOrder pendingOrder);

    // 更新挂单状态
    @Update("UPDATE pending_orders SET status = #{status}, update_time = #{updateTime} " +
            "WHERE pending_order_id = #{pendingOrderId} AND user_id = #{userId}")
    int updatePendingOrderStatus(@Param("pendingOrderId") Integer pendingOrderId, @Param("userId") Integer userId,
                                 @Param("status") String status, @Param("updateTime") LocalDateTime updateTime);

    // 删除挂单
    @Delete("DELETE FROM pending_orders WHERE pending_order_id = #{pendingOrderId} AND user_id = #{userId}")
    int deletePendingOrder(@Param("pendingOrderId") Integer pendingOrderId, @Param("userId") Integer userId);

    // 根据用户ID查询挂单
    @Select("SELECT * FROM pending_orders WHERE user_id = #{userId}")
    List<PendingOrder> findPendingOrdersByUserId(Integer userId);

    // 根据挂单ID查询挂单
    @Select("SELECT * FROM pending_orders WHERE pending_order_id = #{pendingOrderId}")
    PendingOrder findPendingOrderById(Integer pendingOrderId);

    // 查询所有挂单
    @Select("SELECT * FROM pending_orders")
    List<PendingOrder> findAllPendingOrders();
}