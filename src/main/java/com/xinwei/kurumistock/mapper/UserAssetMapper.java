package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.UserAsset;
import org.apache.ibatis.annotations.*;

import java.math.BigDecimal;
import java.util.List;

@Mapper
public interface UserAssetMapper {

    @Select("SELECT * FROM user_assets WHERE user_id = #{userId}")
    UserAsset findByUserId(@Param("userId") Integer userId);

    @Insert("INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, update_time, create_time) " +
            "VALUES (#{userId}, #{accountBalance}, #{totalAssets}, #{positionValue}, #{updateTime}, #{createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "assetId")
    void insert(UserAsset userAsset);

    @Update("UPDATE user_assets SET account_balance = #{accountBalance}, total_assets = #{totalAssets}, " +
            "position_value = #{positionValue}, update_time = #{updateTime} WHERE user_id = #{userId}")
    void update(UserAsset userAsset);

    // 交易结算：按增量调整余额并重算总资产，一条语句完成，并发成交不会互相覆盖。
    // 扣款后余额不能为负：余额不足或没有资产账户时返回 0
    @Update("UPDATE user_assets SET account_balance = COALESCE(account_balance, 0) + #{delta}, " +
            "total_assets = COALESCE(account_balance, 0) + #{delta} + COALESCE(position_value, 0), update_time = now() " +
            "WHERE user_id = #{userId} AND (#{delta} >= 0 OR COALESCE(account_balance, 0) + #{delta} >= 0)")
    int adjustBalance(@Param("userId") int userId, @Param("delta") BigDecimal delta);

    // 交易结算：锁住资产行，同一用户的结算排队执行。没有资产账户时返回 null
    @Select("SELECT user_id FROM user_assets WHERE user_id = #{userId} FOR UPDATE")
    Integer lockByUserId(@Param("userId") int userId);

    @Delete("DELETE FROM user_assets WHERE user_id = #{userId}")
    void deleteByUserId(@Param("userId") Integer userId);
}