package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ProjectTodo;
import com.xinwei.kurumistock.model.Weather;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.sql.Date;
import java.sql.Time;

import static org.assertj.core.api.Assertions.assertThat;

class ToolsMappersIT extends IntegrationTest {

    @Autowired JdbcTemplate jdbc;
    @Autowired WeatherMapper weatherMapper;
    @Autowired ProjectTodoMapper projectTodoMapper;

    @Test
    void weather() {
        jdbc.update("INSERT INTO city_info (city_name, city_key) VALUES ('测试市', 'T101')");
        assertThat(weatherMapper.getKeyByCity("测试市")).isEqualTo("T101");

        Weather weather = new Weather();
        weather.setCityName("测试市");
        weather.setCityKey("T101");
        weather.setDate(Date.valueOf("2026-10-01"));
        weather.setTemperatureHigh("25℃");
        weather.setTemperatureLow("15℃");
        weather.setAqi(50);
        weather.setSunrise(Time.valueOf("06:30:00"));
        weather.setSunset(Time.valueOf("18:00:00"));
        weatherMapper.insertWeather(weather);

        Weather saved = weatherMapper.getWeatherByCityKeyAndDate("T101", Date.valueOf("2026-10-01")).get(0);
        assertThat(saved.getTemperatureHigh()).isEqualTo("25℃");
        assertThat(saved.getCreatedAt()).isNotNull();
        assertThat(weatherMapper.getWeatherById(saved.getId()).getCityName()).isEqualTo("测试市");
        assertThat(weatherMapper.getWeatherByCityKey("T101")).hasSize(1);
        assertThat(weatherMapper.getWeatherByDate(Date.valueOf("2026-10-01"))).isNotEmpty();
        assertThat(weatherMapper.getAllWeather()).isNotEmpty();

        weather.setTemperatureHigh("27℃");
        weatherMapper.updateWeather(weather);
        assertThat(weatherMapper.getWeatherById(saved.getId()).getTemperatureHigh()).isEqualTo("27℃");

        assertThat(weatherMapper.deleteWeather(saved.getId())).isEqualTo(1);
    }

    @Test
    void projectTodo() {
        ProjectTodo todo = new ProjectTodo();
        todo.setUser_id(7L);
        todo.setParent_Id("p1");
        todo.setTitle("写周报");
        todo.setType("task");
        todo.setEnd_Tag(0);
        todo.setStatus("todo");
        todo.setCreator("tester");
        todo.setCreator_Id("42");
        projectTodoMapper.insertProjectTodo(todo);
        assertThat(todo.getId()).isNotNull();

        ProjectTodo saved = projectTodoMapper.getProjectTodoById(todo.getId());
        assertThat(saved.getTitle()).isEqualTo("写周报");
        assertThat(saved.getParent_Id()).isEqualTo("p1");
        assertThat(saved.getCreator_Id()).isEqualTo("42");
        assertThat(saved.getCreate_Time()).isNotNull();

        assertThat(saved.getUser_id()).isEqualTo(7L);

        saved.setStatus("done");
        projectTodoMapper.updateProjectTodo(saved);
        assertThat(projectTodoMapper.findVisibleTodos(7, false)).extracting(ProjectTodo::getStatus).containsExactly("done");
        assertThat(projectTodoMapper.findVisibleTodos(8, false)).isEmpty();

        // 更新、删除都带所有者条件：所有者对不上时不影响
        projectTodoMapper.deleteProjectTodo(todo.getId(), 8L);
        assertThat(projectTodoMapper.getProjectTodoById(todo.getId())).isNotNull();
        projectTodoMapper.deleteProjectTodo(todo.getId(), 7L);
        assertThat(projectTodoMapper.getProjectTodoById(todo.getId())).isNull();
    }
}
