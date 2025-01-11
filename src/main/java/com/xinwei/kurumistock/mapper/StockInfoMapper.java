package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.StockInfo;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface StockInfoMapper extends BaseMapper<StockInfo> {
    @Select("select * from stock_info where  stock_number=#{stockNumber}")
    List<StockInfo> findStockInfo(String stockNumber);
}
