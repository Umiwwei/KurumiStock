package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.UserAsset;
import org.apache.ibatis.annotations.*;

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

    @Delete("DELETE FROM user_assets WHERE user_id = #{userId}")
    void deleteByUserId(@Param("userId") Integer userId);
}