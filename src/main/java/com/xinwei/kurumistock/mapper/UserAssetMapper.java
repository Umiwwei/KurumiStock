package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.UserAsset;
import org.apache.ibatis.annotations.*;


@Mapper
public interface UserAssetMapper {

    @Select("SELECT * FROM user_assets WHERE user_id = #{userId}")
    UserAsset findByUserId(@Param("userId") Integer userId);

    // 开户。调用方要在同一个事务里用 FundsService.recordOpening 记期初流水
    @Insert("INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, update_time, create_time) " +
            "VALUES (#{userId}, COALESCE(#{accountBalance}, 0), #{totalAssets}, #{positionValue}, #{updateTime}, #{createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "assetId")
    void insert(UserAsset userAsset);

    // 只改展示用的两列。余额（account_balance、frozen_balance）只能通过 FundsService 修改，这样每次变动都有流水
    @Update("UPDATE user_assets SET total_assets = #{totalAssets}, " +
            "position_value = #{positionValue}, update_time = #{updateTime} WHERE user_id = #{userId}")
    void updateDerived(UserAsset userAsset);

    // 交易结算：锁住资产行，同一用户的结算排队执行。没有资产账户时返回 null
    @Select("SELECT user_id FROM user_assets WHERE user_id = #{userId} FOR UPDATE")
    Integer lockByUserId(@Param("userId") int userId);

    @Delete("DELETE FROM user_assets WHERE user_id = #{userId}")
    void deleteByUserId(@Param("userId") Integer userId);
}