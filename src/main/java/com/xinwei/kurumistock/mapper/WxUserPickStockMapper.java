package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxUserPickStock;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface WxUserPickStockMapper {

    // 根据用户ID查询所有自选股票
    @Select("SELECT * FROM user_pick_stock WHERE user_id = #{userId}")

    @Results({
            @Result(column = "stock_number", property = "stockNumber"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "pick_time", property = "pickTime"),
            @Result(column = "importance_rate", property = "importanceRate")
    })

    List<WxUserPickStock> getPickStocksByUserId(int userId);

    // 插入新的自选股票记录
    @Insert("INSERT INTO user_pick_stock (stock_number, user_id, pick_time, importance_rate) " +
            "VALUES (#{stockNumber}, #{userId}, NOW(), #{importanceRate})")
    int insertPickStock(WxUserPickStock userPickStock);

    // 更新自选股票记录
    @Update("UPDATE user_pick_stock SET importance_rate = #{importanceRate} WHERE stock_number = #{stockNumber} AND user_id = #{userId}")
    int updatePickStock(WxUserPickStock userPickStock);

    // 删除自选股票记录
    @Delete("DELETE FROM user_pick_stock WHERE stock_number = #{stockNumber} AND user_id = #{userId}")
    int deletePickStock(String stockNumber, int userId);
}
