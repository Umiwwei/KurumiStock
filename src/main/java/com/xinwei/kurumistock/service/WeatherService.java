package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.WeatherMapper;
import com.xinwei.kurumistock.model.Weather;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.Date;
import java.util.List;

@Service
public class WeatherService {
    @Autowired
    private WeatherMapper weatherMapper;

    public void insertWeather(Weather weather) {
        weatherMapper.insertWeather(weather);
    }

    public Weather getWeatherById(Long id) {
        return weatherMapper.getWeatherById(id);
    }

    public List<Weather> getAllWeather() {
        return weatherMapper.getAllWeather();
    }

    public List<Weather> getWeatherByCityAndDate(String city, Date date) {
        if (city.endsWith("市")) {
            city = city.substring(0, city.length() - 1);
        }
//        System.out.println("city:"+city);
        String citykey=getKeyByCity(city);
        return weatherMapper.getWeatherByCityKeyAndDate(citykey, date);
    }

    public List<Weather> getWeatherByDate(Date date) {//通过日期
        return weatherMapper.getWeatherByDate(date);
    }

    public List<Weather> getWeatherByCityKey(String city_key) {//通过城市代码找
        return weatherMapper.getWeatherByCityKey(city_key);
    }

    public String getKeyByCity(String city) {//得到城市代码
        return weatherMapper.getKeyByCity(city);
    }

    public void updateWeather(Weather weather) {
        weatherMapper.updateWeather(weather);
    }

    public boolean deleteWeather(Long id) {
        int result=weatherMapper.deleteWeather(id);
        if(result>0){
            return true;
        }else {
            return false;
        }
    }
}
