package com.xinwei.kurumistock.provider;
import org.apache.ibatis.jdbc.SQL;
import org.springframework.util.StringUtils;

import java.util.Map;

public class StockProvider {
    public String findStockByParams(Map<String, Object> params) {
        return new SQL() {{
            SELECT("*");
            FROM("stock_data_history");

            if (params.get("stockNumber") != null) {
                WHERE("stock_number = #{stockNumber}");
            }
            if (params.get("beginTime") != null&&params.get("beginTime") != "") {
                WHERE("get_time >= #{beginTime}");
            }
            ORDER_BY("get_time DESC"); // 降序排序
        }}.toString();
    }
    public String DetailedQueryStock(String stockNumber,
                                     String stockName,
                                     String exchangePlace,
                                     String beginTime,
                                     String endTime,
                                     int offset,
                                     int size) {
        return new SQL() {{
            SELECT("s.stock_number, i.stock_name, i.exchange_place, s.open_price, s.get_time, s.close_price");
            FROM("stock_data_history s");
            LEFT_OUTER_JOIN("stock_info i ON s.stock_number = i.stock_number");
            if (StringUtils.hasText(stockNumber)) {
                WHERE("s.stock_number LIKE CONCAT('%', #{stockNumber}, '%')");
            }
            if (StringUtils.hasText(stockName)) {
                WHERE("i.stock_name LIKE CONCAT('%', #{stockName}, '%')");
            }
            if (StringUtils.hasText(exchangePlace)) {
                if (exchangePlace.equals("sz")) {
                    WHERE("i.exchange_place like CONCAT('%', '深圳', '%')");
                }
                if (exchangePlace.equals("bj")) {
                    WHERE("i.exchange_place like CONCAT('%', '北京', '%')");
                }
                if (exchangePlace.equals("sh")) {
                    WHERE("i.exchange_place like CONCAT('%', '上海', '%')");
//            }
                }
                if (StringUtils.hasText(beginTime)) {
                    WHERE("get_time >= #{beginTime}");
                }
                if (StringUtils.hasText(endTime)) {
                    WHERE("get_time <= #{endTime}");
                }
            }
            ORDER_BY("s.get_time DESC");
//            LIMIT("#{offset}, #{size}");
        }}.toString();
    }
}
