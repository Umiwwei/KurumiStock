package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.UserPosition;
import com.xinwei.kurumistock.mapper.UserPositionMapper;
import org.springframework.stereotype.Service;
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

    public int addPosition(UserPosition userPosition) {
        return userPositionMapper.insertPosition(userPosition);
    }

    public int updatePosition(UserPosition userPosition) {
        return userPositionMapper.updatePosition(userPosition);
    }

    public int deletePosition(int positionId) {
        return userPositionMapper.deletePosition(positionId);
    }
}

