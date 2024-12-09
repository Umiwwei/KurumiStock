package com.xinwei.kurumistock.model;

import java.sql.Time;
import java.time.LocalDate;
import java.util.Date;

import lombok.Data;

@Data
public class Weather {


    private Long id; // 唯一标识符，主键，用于唯一标识每一条天气记录
    private String city_name; // 城市名称（例如：郑州）
    private String city_key; // 城市标识符（例如：郑州对应的城市代码）
    private String parent;
    private Date date; // 日期，表示具体的天气数据日期
    private String temperature_high; // 最高温度，单位：摄氏度
    private String temperature_low; // 最低温度，单位：摄氏度
    private String humidity; // 湿度，表示空气中的水分百分比（例如："35%"）
    private Integer pm25; // PM2.5，细颗粒物的浓度
    private Integer pm10; // PM10，较大颗粒物的浓度
    private String air_quality; // 空气质量评估（例如："良"，"优"）
    private String wind_direction; // 风向（例如："东北风"）
    private String wind_level; // 风力等级（例如："2级"）
    private String weather_type; // 天气类型（例如："晴"，"多云"）
    private Integer aqi; // 空气质量指数（AQI）
    private Time sunrise; // 日出时间，格式为 LocalTime（例如："07:19"）
    private Time sunset; // 日落时间，格式为 LocalTime（例如："17:14"）
    private String notice; // 天气相关的建议或注意事项（例如："阴晴之间，谨防紫外线侵扰"）
    private LocalDate created_at; // 数据记录创建时间
    private LocalDate updated_at; // 数据记录最后更新时间

}
