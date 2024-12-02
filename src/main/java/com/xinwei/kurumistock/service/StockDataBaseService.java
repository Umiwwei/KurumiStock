package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.StockDataBaseMapper;
import com.xinwei.kurumistock.model.Stock;
import com.xinwei.kurumistock.model.StockInfo;
import org.json.JSONException;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.sql.Array;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
public class StockDataBaseService {
    @Autowired
    private StockDataBaseMapper stockDataBaseMapper;
    public List<Stock> getRecord(){
        return stockDataBaseMapper.findAll();
    }
    public List<Stock> getRecordByStockNumber(String StockNumber){
        return stockDataBaseMapper.findStockNumber(StockNumber);
    }
    public List<Stock> getRecordByStockNumberQuery(String stockNumber,JSONObject json){
        Map<String,Object> map = new HashMap<>();
        map.put("stockNumber",stockNumber);
        if(json.has("beginTime")){
            try {
                map.put("beginTime",json.getString("beginTime"));
            } catch (JSONException e) {
                throw new RuntimeException(e);
            }
        }

        return stockDataBaseMapper.findStockByParams(map);
    }
    public List<StockInfo> getInfoByStockNumber(String StockNumber){
        return stockDataBaseMapper.findStockInfo(StockNumber);
    }
}
