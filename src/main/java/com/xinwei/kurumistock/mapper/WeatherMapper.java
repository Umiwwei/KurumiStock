package com.xinwei.kurumistock.mapper;
import com.xinwei.kurumistock.model.Weather;
import org.apache.ibatis.annotations.*;
import org.springframework.format.annotation.DateTimeFormat;

import java.util.Date;
import java.util.List;
@Mapper
public interface WeatherMapper {

    @Insert("INSERT INTO weather_data (city_name, city_key, date, parent, temperature_high, temperature_low, humidity, pm25, pm10, air_quality, wind_direction, wind_level, weather_type, aqi, sunrise, sunset, notice, created_at, updated_at) " +
            "VALUES (#{city_name}, #{city_key}, #{date},#{parent} ,#{temperature_high}, #{temperature_low}, #{humidity}, #{pm25}, #{pm10}, #{air_quality}, #{wind_direction}, #{wind_level}, #{weather_type}, #{aqi}, #{sunrise}, #{sunset}, #{notice}, NOW(), NOW())")
    void insertWeather(Weather weather);

    @Select("SELECT * FROM weather_data WHERE id = #{id}")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    Weather getWeatherById(Long id);

    @Select("SELECT * FROM weather_data WHERE city_name = #{city} AND date = #{date}")
    @DateTimeFormat(pattern = "yyyy-MM-dd")
    List<Weather> getWeatherByCityAndDate(@Param("city") String city, @Param("date") Date date);

    @Select("SELECT city_key FROM city_info WHERE city_name = #{city}")
    String getKeyByCity(String city);

    @Update("UPDATE weather_data SET city_name = #{city_name},parent=#{parent} ,temperature_high = #{temperature_high}, temperature_low = #{temperature_low}, humidity = #{humidity}, pm25 = #{pm25}, pm10 = #{pm10}, air_quality = #{air_quality}, wind_direction = #{wind_direction}, wind_level = #{wind_level}, weather_type = #{weather_type}, aqi = #{aqi}, sunrise = #{sunrise}, sunset = #{sunset}, notice = #{notice}, updated_at = NOW() WHERE city_key= #{city_key} and date =#{date}")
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
