package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.Stock;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface StockDataBaseMapper {
    @Select("select * from stock_data_history")
    List<Stock> findAll();
    @Select("select * from stock_data_history where stock_number=#{stockNumber}")
    List<Stock> findStockNumber(String stockNumber);
}
