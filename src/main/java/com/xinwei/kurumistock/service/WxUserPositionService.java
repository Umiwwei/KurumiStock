package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.WxUserPositionMapper;
import com.xinwei.kurumistock.model.WxUserPosition;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class WxUserPositionService {

    private final WxUserPositionMapper userPositionMapper;

    public WxUserPositionService(WxUserPositionMapper userPositionMapper) {
        this.userPositionMapper = userPositionMapper;
    }

    public List<WxUserPosition> getPositionsByUserId(int userId) {
        return userPositionMapper.getPositionsByUserId(userId);
    }

    public int addPosition(WxUserPosition userPosition) {
        return userPositionMapper.insertPosition(userPosition);
    }

    public int updatePosition(WxUserPosition userPosition) {
        return userPositionMapper.updatePosition(userPosition);
    }

    public WxUserPosition getPositionById(int positionId) {
        return userPositionMapper.getPositionById(positionId);
    }

    public int deletePosition(int positionId, int ownerId) {
        return userPositionMapper.deletePosition(positionId, ownerId);
    }
}

