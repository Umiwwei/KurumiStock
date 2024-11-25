package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.Stock;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface StockDataBaseMapper {
    @Select("select * from stock_data_realtime")
    List<Stock> findAll();
}
