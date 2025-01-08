package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.StockDataHistory;
import com.xinwei.kurumistock.model.StockInfo;
import com.xinwei.kurumistock.provider.StockProvider;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.SelectProvider;

import java.util.List;
import java.util.Map;

@Mapper
public interface StockDataBaseMapper extends BaseMapper<StockDataHistory> {
    @Select("select * from stock_data_history")
    List<StockDataHistory> findAll();
    @Select("select * from stock_data_history where stock_number=#{stockNumber}")
    List<StockDataHistory> findStockNumber(String stockNumber);
    @Select("select * from stock_info where  stock_number=#{stockNumber}")
    List<StockInfo> findStockInfo(String stockNumber);
    @SelectProvider(type = StockProvider.class, method = "findStockByParams")
    List<StockDataHistory> findStockByParams(Map<String, Object> params);
}
