package com.xinwei.wexin.service;

import com.xinwei.wexin.mapper.WxUserPositionMapper;
import com.xinwei.wexin.model.WxUserPosition;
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

    public int deletePosition(int positionId) {
        return userPositionMapper.deletePosition(positionId);
    }
}

