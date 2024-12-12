package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.RealStock;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface RealStockDataMapper {
    @Select("select * from stock_data_realtime where stock_number=#{stockNumber} and get_time > #{nowTime}")
    public List<RealStock> findRealStockDataByStockNumber(String stockNumber,String nowTime);
}
