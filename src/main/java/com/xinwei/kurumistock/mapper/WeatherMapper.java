package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.Weather;
import org.apache.ibatis.annotations.*;
import org.springframework.format.annotation.DateTimeFormat;

import java.util.Date;
import java.util.List;
@Mapper
public interface WeatherMapper {

    @Insert("INSERT INTO weather_data (city_name, city_key, date, parent, temperature_high, temperature_low, humidity, pm25, pm10, air_quality, wind_direction, wind_level, weather_type, aqi, sunrise, sunset, notice, created_at, updated_at) " +
            "VALUES (#{cityName}, #{cityKey}, #{date},#{parent} ,#{temperatureHigh}, #{temperatureLow}, #{humidity}, #{pm25}, #{pm10}, #{airQuality}, #{windDirection}, #{windLevel}, #{weatherType}, #{aqi}, #{sunrise}, #{sunset}, #{notice}, NOW(), NOW())")
    void insertWeather(Weather weather);

    @Select("SELECT * FROM weather_data WHERE id = #{id}")
    Weather getWeatherById(Long id);

    @Select("SELECT * FROM weather_data WHERE city_key = #{citykey} AND date = #{date}")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    List<Weather> getWeatherByCityKeyAndDate(String citykey, Date date);

    @Select("SELECT city_key FROM city_info WHERE city_name = #{city}")
    String getKeyByCity(String city);

    @Update("UPDATE weather_data SET city_name = #{cityName},parent=#{parent} ,temperature_high = #{temperatureHigh}, temperature_low = #{temperatureLow}, humidity = #{humidity}, pm25 = #{pm25}, pm10 = #{pm10}, air_quality = #{airQuality}, wind_direction = #{windDirection}, wind_level = #{windLevel}, weather_type = #{weatherType}, aqi = #{aqi}, sunrise = #{sunrise}, sunset = #{sunset}, notice = #{notice}, updated_at = NOW() WHERE city_key= #{cityKey} and date =#{date}")
    void updateWeather(Weather weather);

    @Delete("DELETE FROM weather_data WHERE id = #{id}")
    int deleteWeather(Long id);

    @Select("SELECT * FROM weather_data WHERE city_key=#{city_key}")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    List<Weather> getWeatherByCityKey(String city_key);

    @Select("SELECT * FROM weather_data where date=#{date}")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    List<Weather> getWeatherByDate(Date date);

    @Select("SELECT * FROM weather_data")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    List<Weather> getAllWeather();
}
