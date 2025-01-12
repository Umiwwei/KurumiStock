package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ProjectTodo;
import com.xinwei.kurumistock.model.Weather;
import com.xinwei.kurumistock.service.WeatherService;
import org.apache.tomcat.util.http.fileupload.ByteArrayOutputStream;
import org.json.JSONArray;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.ConfigurableTransactionManager;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.RestTemplate;
import org.json.JSONObject;

import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.sql.Time;
import java.text.ParseException;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/weather")
public class WeatherController {

    @Autowired
    private WeatherService weatherService;
    private final RestTemplate restTemplate; // 依赖注入 RestTemplate
    @Autowired
    private ConfigurableTransactionManager configurableTransactionManager;

    public WeatherController(WeatherService weatherService, RestTemplate restTemplate) {
        this.weatherService = weatherService;
        this.restTemplate = restTemplate;
    }

    @PostMapping("/add")
    public void addWeather(@RequestBody Weather weather) {
        weatherService.insertWeather(weather);
    }

    @GetMapping("/get/{id}")
    public Weather getWeatherByid(@PathVariable Long id) {
        return weatherService.getWeatherById(id);
    }

    @GetMapping("/query")
    public List<Weather> getWeatherByCityAndDate(@RequestParam(value = "city", required = false) String city, @RequestParam(value = "date", required = false) @DateTimeFormat(pattern = "yyyy-MM-dd") Date date) throws ParseException {
        System.out.println("city:"+city);
        System.out.println("date:"+date);

        if(city!=null && date==null) {//根据citykey更新
            String key=weatherService.getKeyByCity(city);
            updateWeather(key);
            System.out.println("根据城市："+weatherService.getWeatherByCityKey(key));
            return weatherService.getWeatherByCityKey(key);
        }
        else if(date!=null && city==null) {
//            System.out.println("city by date:"+weatherService.getWeatherByDate(date));
            return weatherService.getWeatherByDate(date);
        }else if(date!=null && city!=null) {
            String key=weatherService.getKeyByCity(city);
            updateWeather(key);
            return weatherService.getWeatherByCityAndDate(city, date);
        }
//        System.out.println("[WeatherController]用户更新记录:"+city+" "+date);
        return weatherService.getAllWeather();
    }


    @PostMapping("/update")
    public ResponseEntity<String> updateWeather(String key) throws ParseException {
        Weather weather = new Weather();

        String Url = "http://t.weather.sojson.com/api/weather/city/"; // 外部天气API的URL
        String apiUrl=Url+key;
        // 调用外部接口获取天气数据
        ResponseEntity<String> response = restTemplate.exchange(
                apiUrl,
                HttpMethod.GET,
                null,
                String.class
        );

//        System.out.println("Json:"+response.getBody());

        String externalWeatherData = response.getBody(); // 获取外部接口返回的天气数据
        JSONObject jsonObject = new JSONObject(externalWeatherData);
        // 在这里可以对外部接口返回的数据进行处理，然后调用服务层的更新方法
        if (externalWeatherData != null) {
            JSONObject cityInfo = jsonObject.getJSONObject("cityInfo");

//            System.out.println("cityInfo:"+cityInfo);

            weather.setCityName(cityInfo.getString("city"));
            weather.setCityKey(cityInfo.getString("citykey"));
            weather.setParent(cityInfo.getString("parent"));

            JSONObject data = jsonObject.getJSONObject("data");
//            System.out.println("data:"+data);

            JSONArray forecast=data.getJSONArray("forecast");
//            System.out.println("forecast:"+forecast);

            SimpleDateFormat dateFormat = new SimpleDateFormat("yyyy-MM-dd");
            SimpleDateFormat timeFormat = new SimpleDateFormat("HH:mm");


            for(int i=0; i<forecast.length(); i++) {
                if(i==0){
                    weather.setPm10(data.getInt("pm10"));
                    weather.setPm25(data.getInt("pm25"));
                    weather.setHumidity(data.getString("shidu"));
                    weather.setAirQuality(data.getString("quality"));
                }else {
                    weather.setPm10(null);
                    weather.setPm25(null);
                    weather.setHumidity(null);
                    weather.setAirQuality(null);
                }
                JSONObject forecastItem=forecast.getJSONObject(i);
                weather.setDate(dateFormat.parse(forecastItem.getString("ymd")));
                weather.setTemperatureHigh(forecastItem.getString("high"));
                weather.setTemperatureLow(forecastItem.getString("low"));
                weather.setWindDirection(forecastItem.getString("fx"));
                weather.setWindLevel(forecastItem.getString("fl"));
                weather.setWeatherType(forecastItem.getString("type"));
                weather.setNotice(forecastItem.getString("notice"));

                String sunriseString = forecastItem.getString("sunrise");
                // 定义时间格式（假设时间格式是 "HH:mm"）
                Date sunriseDate = timeFormat.parse(sunriseString);
                Time sunriseTime = new Time(sunriseDate.getTime());
                weather.setSunrise(sunriseTime);

                String sunsetString = forecastItem.getString("sunset");
                // 定义时间格式（假设时间格式是 "HH:mm"）
                Date sunsetDate = timeFormat.parse(sunsetString);
                Time sunsetTime = new Time(sunsetDate.getTime());
                weather.setSunset(sunsetTime);

                weather.setAqi(forecastItem.getInt("aqi"));

                if(!(weatherService.getWeatherByCityAndDate(weather.getCityName(), weather.getDate())).isEmpty()) {
//                    System.out.println(weatherService.getWeatherByCityAndDate(weather.getCity_name(), weather.getDate()));
//                    System.out.println((weatherService.getWeatherByCityAndDate(weather.getCity_name(), weather.getDate())).isEmpty());
//                    System.out.println("更新");
                    weatherService.updateWeather(weather);

                }else {
//                    System.out.println(weatherService.getWeatherByCityAndDate(weather.getCity_name(), weather.getDate()));
//                    System.out.println((weatherService.getWeatherByCityAndDate(weather.getCity_name(), weather.getDate())).isEmpty());
//                    System.out.println("插入");
                    weatherService.insertWeather(weather);

                };

            }
        }

        return null;
    }

    @DeleteMapping("/delete/{id}")
    public List<Weather> deleteWeather(@PathVariable Long id,@RequestParam(value = "city", required = false) String city, @RequestParam(value = "date", required = false) @DateTimeFormat(pattern = "yyyy-MM-dd") Date date) throws ParseException {
        if(weatherService.deleteWeather(id)){
            if(city!=null && date==null) {
                String key=weatherService.getKeyByCity(city);
                System.out.println("删除后的天气："+weatherService.getWeatherByCityKey(key));
                return weatherService.getWeatherByCityKey(key);
            }else if(date!=null && city==null) {
                return weatherService.getWeatherByDate(date);
            }else if(date!=null && city!=null) {
                return weatherService.getWeatherByCityAndDate(city, date);
            }
        }
        return null;
    }

    //下载
    @GetMapping("/download")
    public ResponseEntity<byte[]> downloadTodoList() throws IOException {
        // 获取所有项目待办事项
        List<Weather> WeatherList = weatherService.getAllWeather();

        // 创建一个 CSV 内容字符串
        StringBuilder csvContent = new StringBuilder();
        csvContent.append("ID,CityName,CityName,Parent,Date,TemperatureHigh,TemperatureLow,Humidity,Pm25,Pm10,AirQuality,WindDirection,WindLevel,WeatherType,Aqi,Sunrise,Sunset,Notice,CreatedAt,UpdatedAt\n");

        for (Weather weather : WeatherList) {
            csvContent.append(weather.getId())
                    .append(",").append(weather.getCityName())
                    .append(",").append(weather.getCityName())
                    .append(",").append(weather.getParent())
                    .append(",").append(weather.getDate())
                    .append(",").append(weather.getTemperatureHigh())
                    .append(",").append(weather.getTemperatureLow())
                    .append(",").append(weather.getHumidity())
                    .append(",").append(weather.getPm25())
                    .append(",").append(weather.getPm10())
                    .append(",").append(weather.getAirQuality())
                    .append(",").append(weather.getWindDirection())
                    .append(",").append(weather.getWindLevel())
                    .append(",").append(weather.getWeatherType())
                    .append(",").append(weather.getAqi())
                    .append(",").append(weather.getSunrise())
                    .append(",").append(weather.getSunset())
                    .append(",").append(weather.getNotice())
                    .append(",").append(weather.getCreatedAt())
                    .append(",").append(weather.getUpdatedAt())
                    .append("\n");
        }

        // 使用 ZipOutputStream 将 CSV 数据压缩成 ZIP 文件
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try (ZipOutputStream zipOut = new ZipOutputStream(byteArrayOutputStream)) {
            ZipEntry zipEntry = new ZipEntry("weather.csv");
            zipOut.putNextEntry(zipEntry);
            // 使用 OutputStreamWriter 来指定 UTF-8 编码
            Writer writer = new OutputStreamWriter(zipOut, "GBK");
            writer.write(csvContent.toString());
            writer.flush();
            zipOut.closeEntry();
        }

        byte[] zipBytes = byteArrayOutputStream.toByteArray();

        // 设置响应头，指定下载文件的名称
        HttpHeaders headers = new HttpHeaders();
        headers.add(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=todo_list.zip");
        headers.add(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_OCTET_STREAM_VALUE);

        // 返回 ZIP 文件作为响应体
        return ResponseEntity.ok()
                .headers(headers)
                .body(zipBytes);
    }
}
