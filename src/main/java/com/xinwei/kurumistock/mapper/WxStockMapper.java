package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxStock;
import com.xinwei.kurumistock.model.WxStockInfo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface WxStockMapper {

    @Insert("INSERT INTO stock_data_realtime (stock_number, get_time, buy_vol, sell_vol,turnover_rate) " +
            "VALUES (#{stockNumber}, #{getTime}, #{buyVol}, #{sellVol},#{turnoverRate})")
    int insertWxStock(WxStock wxStock);

    @Select("SELECT * FROM stock_data_realtime WHERE stock_number = #{stockNumber} ORDER BY get_time DESC LIMIT 1")
    WxStock selectWxStockByNumber(String stockNumber);

    @Select("SELECT * FROM stock_data_realtime ORDER BY get_time DESC LIMIT 1")
    List<WxStock> selectAllWxStocks();

    @Delete("DELETE FROM stock_data_realtime WHERE stock_number = #{stockNumber}")
    int deleteWxStockByNumber(String stockNumber);

    @Select("select * from stock_info where  stock_name=#{stockName}")
    List<WxStockInfo> findStockInfo(String stockName);
}
