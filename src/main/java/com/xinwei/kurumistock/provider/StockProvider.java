package com.xinwei.kurumistock.provider;
import org.apache.ibatis.jdbc.SQL;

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
}
