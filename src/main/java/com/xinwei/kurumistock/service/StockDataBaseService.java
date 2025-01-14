package com.xinwei.kurumistock.service;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.RealStockDataMapper;
import com.xinwei.kurumistock.mapper.StockDataBaseMapper;
import com.xinwei.kurumistock.mapper.StockInfoMapper;
import com.xinwei.kurumistock.model.RealStock;
import com.xinwei.kurumistock.model.StockDataHistory;
import com.xinwei.kurumistock.model.StockDetailQuery;
import com.xinwei.kurumistock.model.StockInfo;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.web.bind.annotation.RequestParam;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
public class StockDataBaseService {
    @Autowired
    private StockDataBaseMapper stockDataBaseMapper;
    @Autowired
    private RealStockDataMapper realStockDataMapper;
    @Autowired
    private StockInfoMapper stockInfoMapper;

    /*获取所有的历史数据*/
    public List<StockDataHistory> getRecord(){
        return stockDataBaseMapper.findAll();
    }
    /*获取对应股票骗号的历史记录*/
    public List<StockDataHistory> getRecordByStockNumber(String StockNumber){
        return stockDataBaseMapper.findStockNumber(StockNumber);
    }
    /*对历史数据的查询处理*/
    public List<StockDataHistory> getRecordByStockNumberQuery(String stockNumber, JSONObject json){
        Map<String,Object> map = new HashMap<>();
        map.put("stockNumber",stockNumber);
        //若有beginTime的属性就在构造的时候加上查询条件
        if(json.has("beginTime")){
            map.put("beginTime",json.getString("beginTime"));
        }

        return stockDataBaseMapper.findStockByParams(map);
    }
    /*获取对应的股票的信息*/
    public List<StockInfo> getInfoByStockNumber(String StockNumber){
        return stockInfoMapper.findStockInfo(StockNumber);
    }
    /*获取最近的实时股票数据*/
    public List<RealStock> getRecentRealStockByStockNumber(String stockNumber){
        return realStockDataMapper.findRecentRealStockDataByStockNumber(stockNumber);
    }
    /*获取对应的股票编号的股票的实时的数据*/
    public List<RealStock> getRealInfoByStockNumber(String StockNumber){
        //初始化当前的日期
        Date now=new Date();
        // 定义 MySQL 能识别的日期格式
        var mysqlDateFormat = new SimpleDateFormat("yyyy-MM-dd 00:00:00");

        // 格式化日期
        String formattedDate = mysqlDateFormat.format(now);
        System.out.println(formattedDate);
        System.out.println(realStockDataMapper.findRealStockDataByStockNumber(StockNumber,formattedDate));
        return realStockDataMapper.findRealStockDataByStockNumber(StockNumber,formattedDate);
    }
    /**获取高级搜索的历史数据信息**/
    public Page<StockDetailQuery> getDetailQueryHistory(  int page,
                                                          int size,
                                                          String stockNumber,
                                                          String stockName,
                                                          String exchangePlace,
                                                          String beginTime,
                                                          String endTime) {
        int offset = (page - 1) * size;
        List<StockDetailQuery> stockDetailQueries = stockDataBaseMapper.detailedFind(stockNumber, stockName, exchangePlace, beginTime, endTime, offset, size);
        Page<StockDetailQuery> pageResult = new Page<>(page, size);
        pageResult.setRecords(stockDetailQueries);
        return pageResult;
    }
        // 获取某个股票的最新价格，用于挂单判断
        public double getLatestStockPrice (String stockNumber){
            // 假设获取最近的实时数据并返回最新价格
            RealStock realStock = realStockDataMapper.findRecentRealStockDataByStockNumber(stockNumber)
                    .stream()
                    .findFirst()
                    .orElse(null);
            return realStock != null ? realStock.getPrice() : 0.0;
        }

        // 判断是否满足挂单条件
        public boolean isOrderExecutable (String stockNumber,double expectedPrice, String orderType){
            double latestPrice = getLatestStockPrice(stockNumber);
            if (orderType.equals("buy_limit")) {
                return latestPrice <= expectedPrice; // 买入条件：当前价格 <= 期望价格
            } else if (orderType.equals("sell_limit")) {
                return latestPrice >= expectedPrice; // 卖出条件：当前价格 >= 期望价格
            }
            return false;
        }
}