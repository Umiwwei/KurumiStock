package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.PendingOrder;
import org.apache.ibatis.annotations.*;

import java.time.LocalDateTime;
import java.util.List;

@Mapper
public interface PendingOrderMapper {

    // 插入挂单
    @Insert("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, frozen_amount, status, create_time) " +
            "VALUES (#{userId}, #{stockNumber}, #{side}, #{quantity}, #{limitPrice}, #{frozenAmount}, #{status}, #{createTime})")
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

    // 撮合任务用：仍在挂单中的订单
    @Select("SELECT * FROM pending_orders WHERE status = 'pending' ORDER BY pending_order_id")
    List<PendingOrder> findOpenPendingOrders();

    // 撮合时抢占挂单：只有仍为 pending 的才会改成 executed。返回 0 说明已经成交或撤单，
    // 撮合方必须放弃，这样一张挂单最多成交一次
    @Update("UPDATE pending_orders SET status = 'executed', update_time = #{updateTime} " +
            "WHERE pending_order_id = #{pendingOrderId} AND status = 'pending'")
    int markExecutedIfPending(@Param("pendingOrderId") Integer pendingOrderId, @Param("updateTime") LocalDateTime updateTime);

    // 撮合时发现挂单数据不合法（历史脏数据）：作废，不再参与撮合
    @Update("UPDATE pending_orders SET status = 'cancelled', update_time = #{updateTime} " +
            "WHERE pending_order_id = #{pendingOrderId} AND status = 'pending'")
    int rejectIfPending(@Param("pendingOrderId") Integer pendingOrderId, @Param("updateTime") LocalDateTime updateTime);

    // 用户撤单：只能撤自己仍在挂单中的订单，已成交的返回 0
    @Update("UPDATE pending_orders SET status = 'cancelled', update_time = #{updateTime} " +
            "WHERE pending_order_id = #{pendingOrderId} AND user_id = #{userId} AND status = 'pending'")
    int cancelIfPending(@Param("pendingOrderId") Integer pendingOrderId, @Param("userId") Integer userId,
                        @Param("updateTime") LocalDateTime updateTime);
}
