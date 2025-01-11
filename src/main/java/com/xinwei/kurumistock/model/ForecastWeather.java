package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class ForecastWeather {
    private Long id;
    private String cityName; // 城市名称
    private String cityKey; // 城市标识符
    private String forecastDate; // 预报日期
    private String highTemperature; // 高温
    private String lowTemperature; // 低温
    private String week; // 星期几
    private String sunrise; // 日出时间
    private String sunset; // 日落时间
    private Integer aqi; // 空气质量指数
    private String windDirection; // 风向
    private String windLevel; // 风力等级
    private String weatherType; // 天气类型
    private String notice; // 提醒
    private String createdAt; // 创建时间
    private String updatedAt; // 更新时间
}
