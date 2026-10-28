package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.PendingOrderMapper;
import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.model.UserPosition;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Service
public class PendingOrderService {

    @Autowired
    private PendingOrderMapper pendingOrderMapper;

    @Autowired
    private UserPositionService userPositionService;

    @Autowired
    private StockDataBaseService stockDataBaseService;

    @Autowired
    private AssetService assetService;

    @Transactional
    public void createPendingOrder(PendingOrder pendingOrder) {
        pendingOrder.setStatus("pending");
        pendingOrder.setCreateTime(LocalDateTime.now());
        pendingOrderMapper.insertPendingOrder(pendingOrder);
    }

    @Transactional
    public void updatePendingOrderStatus(Integer pendingOrderId, Integer ownerId, String status) {
        pendingOrderMapper.updatePendingOrderStatus(pendingOrderId, ownerId, status, LocalDateTime.now());
    }

    @Transactional
    public void deletePendingOrder(Integer pendingOrderId, Integer ownerId) {
        pendingOrderMapper.updatePendingOrderStatus(pendingOrderId, ownerId, "cancelled", LocalDateTime.now());
        pendingOrderMapper.deletePendingOrder(pendingOrderId, ownerId);
    }

    public List<PendingOrder> getPendingOrdersByUserId(Integer userId) {
        return pendingOrderMapper.findPendingOrdersByUserId(userId);
    }

    public PendingOrder getPendingOrderById(Integer pendingOrderId) {
        return pendingOrderMapper.findPendingOrderById(pendingOrderId);
    }

    public List<PendingOrder> getAllPendingOrders() {
        return pendingOrderMapper.findAllPendingOrders();
    }

    @Scheduled(fixedRate = 10000)
    @Transactional
    public void executePendingOrders() {
        List<PendingOrder> pendingOrders = getAllPendingOrders();
        for (PendingOrder order : pendingOrders) {
            double latestPrice = stockDataBaseService.getLatestStockPrice(order.getStockNumber());
            if (order.getSide().equals("buy") && latestPrice <= order.getLimitPrice().doubleValue()) {
                // 执行买入挂单
                updatePendingOrderStatus(order.getPendingOrderId(), order.getUserId(), "executed");
                // 更新用户持仓
                userPositionService.addPosition(new UserPosition(
                        null,
                        order.getUserId(),
                        order.getStockNumber(),
                        order.getQuantity(),
                        BigDecimal.valueOf(latestPrice),
                        LocalDateTime.now(),
                        "open"
                ));
                // 更新用户余额和总资产
                UserAsset userAsset = assetService.getAssetByUserId(order.getUserId());
                userAsset.setAccountBalance(userAsset.getAccountBalance().subtract(order.getLimitPrice().multiply(order.getQuantity())));
                userAsset.setTotalAssets(userAsset.getAccountBalance().add(userAsset.getPositionValue()));
                assetService.updateAsset(userAsset);
            } else if (order.getSide().equals("sell") && latestPrice >= order.getLimitPrice().doubleValue()) {
                // 执行卖出挂单
                updatePendingOrderStatus(order.getPendingOrderId(), order.getUserId(), "executed");
                // 更新用户持仓
                userPositionService.updatePositionForSell(order.getUserId(), order.getStockNumber(), order.getQuantity());
                // 更新用户余额和总资产
                UserAsset userAsset = assetService.getAssetByUserId(order.getUserId());
                userAsset.setAccountBalance(userAsset.getAccountBalance().add(order.getLimitPrice().multiply(order.getQuantity())));
                userAsset.setTotalAssets(userAsset.getAccountBalance().add(userAsset.getPositionValue()));
                assetService.updateAsset(userAsset);
            }
        }
    }
}