package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.StockDataBaseMapper;
import com.xinwei.kurumistock.mapper.StockInfoMapper;
import com.xinwei.kurumistock.model.*;
import com.xinwei.kurumistock.service.StockDataBaseService;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;

import org.springframework.http.ResponseEntity;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/stock_data")
public class StockDataBaseController {
    @Autowired
    StockDataBaseService stockDataBaseService;
    @Autowired
    StockDataBaseMapper stockDataBaseMapper;
    @Autowired
    StockInfoMapper stockInfoMapper;
    /**获取股票历史数据的所有，不常用,测试用**/
    @GetMapping
    public ResponseEntity<List<StockDataHistory>> getStockData() {
    return ResponseEntity.ok(stockDataBaseService.getRecord());
    }
    /**根据股票的编号获取历史的数据，调试用的**/
    @GetMapping("/{stock_number}")
    public ResponseEntity<List<StockDataHistory>> getByStockNumber(@PathVariable String stock_number) {

        return ResponseEntity.ok(stockDataBaseService.getRecordByStockNumber(stock_number));
    }
    /**根据传入的数据，进行查询股票的历史数据**/

    @PostMapping("/{stock_number}")
    public ResponseEntity<List<StockDataHistory>> getByStockNumberQuery(@PathVariable String stock_number,
                                                                       @RequestBody String body) {
        System.out.println(body);
        JSONObject json=new JSONObject(body);
        return ResponseEntity.ok(stockDataBaseService.getRecordByStockNumberQuery(stock_number,json));
    }
    /**根据传入的股票代码获取股票的信息**/
    @RequestMapping("/info/{stock_number}")
    public ResponseEntity<List<StockInfo>> getStockInfo(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getInfoByStockNumber(stock_number));
    }
    /**查询最近的股票实时的信息**/
    @RequestMapping("/real/recent/{stock_number}")
    public ResponseEntity<List<RealStock>> getRecentRealStock(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getRecentRealStockByStockNumber(stock_number));
    }
    /**根据传入的股票代码获取实时的股票的信息**/
    @RequestMapping("/real/{stock_number}")
    public ResponseEntity<List<RealStock>> getRealStock(@PathVariable String stock_number) {
        return ResponseEntity.ok(stockDataBaseService.getRealInfoByStockNumber(stock_number));
    }
    /***高级搜索历史数据***/
    @RequestMapping("/history/detail_query")
    public ResponseEntity<Page<StockDetailQuery>> getStockHistoryDetailQuery(
                                                                             @RequestParam(defaultValue = "1") int page,
                                                                             @RequestParam(defaultValue = "10") int size,
                                                                             @RequestParam(defaultValue = "") String stockNumber,
                                                                             @RequestParam(defaultValue="") String exchangePlace,
                                                                             @RequestParam(defaultValue = "")String beginTime,
                                                                             @RequestParam(defaultValue = "")String endTime
                                                                             ) {
        System.out.println("11111");
        System.out.println(stockNumber);
        System.out.println(exchangePlace);
        System.out.println(beginTime);
        System.out.println(endTime);
        System.out.println(page);
        System.out.println(size);
        return ResponseEntity.ok(stockDataBaseService.getDetailQueryHistory(page,size,stockNumber,exchangePlace,beginTime,endTime));
//        // 构建查询条件
//        QueryWrapper<StockDataHistory> queryWrapper = new QueryWrapper<>();
//
//        // 如果传入状态，则按状态过滤
//        if (StringUtils.hasText(stockNumber)) {
//            queryWrapper.like("stock_number", stockNumber);
//        }
//        // 按获取时间倒序排序
//        queryWrapper.orderByDesc("get_time");
//
//        // 分页查询
//        Page<StockDataHistory> pageResult = new Page<>(page, size);
//        Page<StockDataHistory> result = stockDataBaseMapper.selectPage(pageResult, queryWrapper);
//        // 获取 stock_number 列表
//        List<String> stockNumbers = result.getRecords().stream()
//                .map(StockDataHistory::getStockNumber)
//                .collect(Collectors.toList());
//        QueryWrapper<StockInfo> queryWrapperInfo = new QueryWrapper<>();
//        queryWrapperInfo.in("stock_number", stockNumbers);
//        if (StringUtils.hasText(exchangePlace)) {
//            if(exchangePlace.equals("sz")){
//                queryWrapperInfo.like("exchange_place", "深圳");
//            }
//            if(exchangePlace.equals("bj")){
//                queryWrapperInfo.like("exchange_place","北京");
//            }
//            if(exchangePlace.equals("sh")){
//                queryWrapperInfo.like("exchange_place","上海");
//            }
//        }
//        // 查询 stock_info 表获取 stock_name
//        List<StockInfo> stockInfoList = stockInfoMapper.selectList(
//                queryWrapperInfo
//        );
//        // 将 stock_info 转换为 Map，包含 stock_name 和 exchange_place
//        Map<String, StockInfo> stockInfoMap = stockInfoList.stream()
//                .collect(Collectors.toMap(StockInfo::getStockNumber, stockInfo -> stockInfo));
//
//        // 转换 StockDataHistory 为 StockHistoryDetailDTO
//        List<StockDetailQuery> dtoList = result.getRecords().stream().map(record -> {
//            StockDetailQuery dto = new StockDetailQuery();
//            dto.setStockNumber(record.getStockNumber());
//            StockInfo stockInfo = stockInfoMap.get(record.getStockNumber());
//            if (stockInfo != null) {
//                dto.setStockName(stockInfo.getStockName());
//                dto.setExchangePlace(stockInfo.getExchangePlace());
//            }
//            dto.setOpenPrice(record.getOpenPrice());
//            dto.setGetTime(record.getGetTime());
//            dto.setClosePrice(record.getClosePrice());
//            return dto;
//        }).collect(Collectors.toList());
//        Page<StockDetailQuery> dtoPage = new Page<>(page, size);
//        dtoPage.setRecords(dtoList);

//        return ResponseEntity.ok(dtoPage);
    }



}
