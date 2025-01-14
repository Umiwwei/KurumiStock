package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserPickStockMapper;
import com.xinwei.kurumistock.model.UserPickStock;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class UserPickStockService {

    @Autowired
    private UserPickStockMapper userPickStockMapper;

    // 获取某个用户的所有自选股票
    public List<UserPickStock> getPickStocksByUserId(int userId) {
        return userPickStockMapper.getPickStocksByUserId(userId);
    }

    // 插入新的自选股票
    public int addPickStock(UserPickStock userPickStock) {
        System.out.println(userPickStock.getStockNumber());
        return userPickStockMapper.insertPickStock(userPickStock);
    }

    // 更新自选股票的关注度
    public int updatePickStock(UserPickStock userPickStock) {
        return userPickStockMapper.updatePickStock(userPickStock);
    }

    // 删除自选股票
    public int deletePickStock(String stockNumber, int userId) {
        return userPickStockMapper.deletePickStock(stockNumber, userId);
    }
}
