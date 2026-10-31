package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxStockInfo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface WxStockMapper {

    // WxStockInfo 的字段名是下划线形式，开启下划线转驼峰后不会自动映射，所以显式声明
    @Select("select * from stock_info where  stock_name=#{stockName}")
    @Results({
            @Result(column = "stock_number", property = "stock_number"),
            @Result(column = "stock_name", property = "stock_name"),
            @Result(column = "exchange_place", property = "exchange_place")
    })
    List<WxStockInfo> findStockInfo(String stockName);
}
