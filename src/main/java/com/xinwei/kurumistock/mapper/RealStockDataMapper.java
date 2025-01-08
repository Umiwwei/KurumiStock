package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.RealStock;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface RealStockDataMapper extends BaseMapper<RealStock> {
    @Select("select * from stock_data_realtime where stock_number=#{stockNumber} and get_time > #{nowTime}")
    public List<RealStock> findRealStockDataByStockNumber(String stockNumber,String nowTime);
    @Select("SELECT * FROM stock_data_realtime WHERE stock_number = #{stockNumber} AND get_time >= (SELECT DATE_SUB(MAX(get_time), INTERVAL 23 HOUR) FROM stock_data_realtime WHERE stock_number = #{stockNumber}) ORDER BY get_time DESC")
    public List<RealStock> findRecentRealStockDataByStockNumber(String stockNumber);
}
