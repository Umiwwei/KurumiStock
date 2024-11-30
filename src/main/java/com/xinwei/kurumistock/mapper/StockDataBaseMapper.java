package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.provider.StockProvider;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.SelectProvider;

import java.util.List;
import java.util.Map;

@Mapper
public interface StockDataBaseMapper {
    @Select("select * from stock_data_history")
    List<Stock> findAll();
    @Select("select * from stock_data_history where stock_number=#{stockNumber}")
    List<Stock> findStockNumber(String stockNumber);
    @Select("select * from stock_info where  stock_number=#{stockNumber}")
    List<StockInfo> findStockInfo(String stockNumber);
    @SelectProvider(type = StockProvider.class, method = "findStockByParams")
    List<Stock> findStockByParams(Map<String, Object> params);
}
