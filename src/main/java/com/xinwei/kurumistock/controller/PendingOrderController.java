package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.PendingOrderService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/pending-orders")
@CrossOrigin(origins = "http://localhost:5173")
public class PendingOrderController {

    @Autowired
    private PendingOrderService pendingOrderService;

    // 创建挂单
    @PostMapping
    public ResponseEntity<Void> createPendingOrder(@RequestBody PendingOrder pendingOrder) {
        pendingOrderService.createPendingOrder(pendingOrder);
        return ResponseEntity.ok().build();
    }

    // 撤单：只接受 status=cancelled，且只能撤仍在挂单中的订单（成交只由撮合任务完成）
    @PutMapping("/{pendingOrderId}/status")
    public ResponseEntity<Void> updatePendingOrderStatus(@PathVariable Integer pendingOrderId, @RequestParam String status) {
        pendingOrderService.updatePendingOrderStatus(pendingOrderId, ownedOrder(pendingOrderId).getUserId(), status);
        return ResponseEntity.ok().build();
    }

    // 删除挂单
    @DeleteMapping("/{pendingOrderId}")
    public ResponseEntity<Void> deletePendingOrder(@PathVariable Integer pendingOrderId) {
        pendingOrderService.deletePendingOrder(pendingOrderId, ownedOrder(pendingOrderId).getUserId());
        return ResponseEntity.ok().build();
    }

    // 获取用户的所有挂单
    @GetMapping("/user/{userId}")
    public ResponseEntity<List<PendingOrder>> getPendingOrdersByUserId(@PathVariable Integer userId) {
        List<PendingOrder> pendingOrders = pendingOrderService.getPendingOrdersByUserId(userId);
        return ResponseEntity.ok(pendingOrders);
    }

    // 获取单个挂单
    @GetMapping("/{pendingOrderId}")
    public ResponseEntity<PendingOrder> getPendingOrderById(@PathVariable Integer pendingOrderId) {
        return ResponseEntity.ok(ownedOrder(pendingOrderId));
    }

    // 获取所有挂单（管理员）
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping
    public ResponseEntity<List<PendingOrder>> getAllPendingOrders() {
        List<PendingOrder> pendingOrders = pendingOrderService.getAllPendingOrders();
        return ResponseEntity.ok(pendingOrders);
    }

    /** 只能操作自己的挂单（管理员除外），否则 404。 */
    private PendingOrder ownedOrder(Integer pendingOrderId) {
        return CurrentUser.requireOwned(pendingOrderService.getPendingOrderById(pendingOrderId), PendingOrder::getUserId);
    }
}
