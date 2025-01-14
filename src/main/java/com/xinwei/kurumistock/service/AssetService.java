package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.model.UserAsset;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

@Service
public class AssetService {

    @Autowired
    private UserAssetMapper userAssetMapper;

    /**
     * 根据用户ID查询资产信息
     *
     * @param userId 用户ID
     * @return 用户资产信息
     */
    public UserAsset getAssetByUserId(Integer userId) {
        return userAssetMapper.findByUserId(userId);
    }

    /**
     * 添加资产信息
     *
     * @param userAsset 用户资产信息
     */
    public void addAsset(UserAsset userAsset) {
        userAssetMapper.insert(userAsset);
    }

    /**
     * 更新资产信息
     *
     * @param userAsset 用户资产信息
     */
    public void updateAsset(UserAsset userAsset) {
        userAssetMapper.update(userAsset);
    }

    /**
     * 根据用户ID删除资产信息
     *
     * @param userId 用户ID
     */
    public void deleteAssetByUserId(Integer userId) {
        userAssetMapper.deleteByUserId(userId);
    }
}