package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.UserPosition;
import com.xinwei.kurumistock.mapper.UserPositionMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.List;

@Service
public class UserPositionService {

    private final UserPositionMapper userPositionMapper;

    public UserPositionService(UserPositionMapper userPositionMapper) {
        this.userPositionMapper = userPositionMapper;
    }

    public List<UserPosition> getPositionsByUserId(int userId) {
        return userPositionMapper.getPositionsByUserId(userId);
    }

    // 获取用户的某个股票的持仓
    public List<UserPosition> getPositionsByUserIdAndStockNumber(int userId, String stockNumber) {
        return userPositionMapper.getPositionsByUserIdAndStockNumber(userId, stockNumber);
    }

    // 获取特定持仓记录
    public UserPosition getPositionById(int positionId) {
        return userPositionMapper.getPositionById(positionId);
    }

    // 添加用户持仓
    @Transactional
    public int addPosition(UserPosition userPosition) {
        // 检查是否已经存在相同股票代码的持仓记录
        List<UserPosition> existingPositions = userPositionMapper.getPositionsByUserIdAndStockNumber(userPosition.getUserId(), userPosition.getSymbol());
        if (!existingPositions.isEmpty()) {
            // 如果存在，则更新持仓数量
            UserPosition existingPosition = existingPositions.get(0);
            existingPosition.setQuantity(existingPosition.getQuantity().add(userPosition.getQuantity()));
            return userPositionMapper.updatePosition(existingPosition);
        } else {
            // 如果不存在，则插入新的持仓记录
            return userPositionMapper.insertPosition(userPosition);
        }
    }

    // 更新用户持仓
    @Transactional
    public int updatePosition(UserPosition userPosition) {
        return userPositionMapper.updatePosition(userPosition);
    }

    // 删除用户持仓
    @Transactional
    public int deletePosition(int positionId, int ownerId) {
        return userPositionMapper.deletePosition(positionId, ownerId);
    }

    // 卖出股票时更新用户持仓
    @Transactional
    public void updatePositionForSell(int userId, String stockNumber, BigDecimal quantity) {
        // 获取用户的某个股票的持仓
        List<UserPosition> positions = userPositionMapper.getPositionsByUserIdAndStockNumber(userId, stockNumber);
        if (positions != null && !positions.isEmpty()) {
            for (UserPosition position : positions) {
                if (position.getQuantity().compareTo(quantity) >= 0) {
                    // 减少持仓数量
                    BigDecimal newQuantity = position.getQuantity().subtract(quantity);
                    if (newQuantity.compareTo(BigDecimal.ZERO) > 0) {
                        // 更新持仓数量
                        position.setQuantity(newQuantity);
                        userPositionMapper.updatePosition(position);
                    } else {
                        // 如果持仓数量为 0，则删除该持仓
                        userPositionMapper.deletePosition(position.getPositionId(), position.getUserId());
                    }
                    break;
                }
            }
        }
    }

    // 卖出特定持仓记录中的股票
    @Transactional
    public void sellPosition(int positionId, BigDecimal quantity) {
        // 获取持仓记录
        UserPosition position = userPositionMapper.getPositionById(positionId);
        if (position != null) {
            // 减少持仓数量
            BigDecimal newQuantity = position.getQuantity().subtract(quantity);
            if (newQuantity.compareTo(BigDecimal.ZERO) > 0) {
                // 更新持仓数量
                position.setQuantity(newQuantity);
                userPositionMapper.updatePosition(position);
            } else {
                // 如果持仓数量为 0，则删除该持仓
                userPositionMapper.deletePosition(positionId, position.getUserId());
            }
        }
    }
}