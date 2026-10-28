package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface WxStockMapper {

    // WxStock / WxStockInfo 的字段名是下划线形式，开启下划线转驼峰后不会自动映射，所以显式声明
    @Insert("INSERT INTO stock_data_realtime (stock_number, get_time, new_price, buy_vol, sell_vol, turnover_rate) " +
            "VALUES (#{stock_number}, #{get_time}, #{new_price}, #{buy_vol}, #{sell_vol}, #{turnover_rate})")
    int insertWxStock(WxStock wxStock);

    @Select("SELECT * FROM stock_data_realtime WHERE stock_number = #{stockNumber} ORDER BY get_time DESC LIMIT 1")
    @Results(id = "wxStock", value = {
            @Result(column = "stock_number", property = "stock_number"),
            @Result(column = "get_time", property = "get_time"),
            @Result(column = "new_price", property = "new_price"),
            @Result(column = "buy_vol", property = "buy_vol"),
            @Result(column = "sell_vol", property = "sell_vol"),
            @Result(column = "turnover_rate", property = "turnover_rate")
    })
    WxStock selectWxStockByNumber(String stockNumber);

    @Select("SELECT * FROM stock_data_realtime ORDER BY get_time DESC LIMIT 1")
    @ResultMap("wxStock")
    List<WxStock> selectAllWxStocks();

//    @Update("UPDATE stock_data_realtime SET get_time = #{getTime}, open_price = #{openPrice}, close_price = #{closePrice}, highest_price = #{highestPrice}, lowest_price = #{lowestPrice}, turnover = #{turnover}, turnover_price = #{turnoverPrice}, amplitude = #{amplitude}, price_amplitude = #{priceAmplitude}, price_change = #{priceChange}, turnover_rate = #{turnoverRate} " +
//            "WHERE stock_number = #{stockNumber}")
//    int updateWxStock(WxStock wxStock);

    @Delete("DELETE FROM stock_data_realtime WHERE stock_number = #{stockNumber}")
    int deleteWxStockByNumber(String stockNumber);

    @Select("select * from stock_info where  stock_name=#{stockName}")
    @Results({
            @Result(column = "stock_number", property = "stock_number"),
            @Result(column = "stock_name", property = "stock_name"),
            @Result(column = "exchange_place", property = "exchange_place")
    })
    List<WxStockInfo> findStockInfo(String stockName);
}
