package com.xinwei.kurumistock.support;

import com.xinwei.kurumistock.mapper.UserManagementMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.UUID;

/** 测试数据构造：每次生成不冲突的用户名和邮箱。 */
@Component
public class TestData {

    private final UserManagementMapper userManagementMapper;
    private final JdbcTemplate jdbc;

    public TestData(UserManagementMapper userManagementMapper, JdbcTemplate jdbc) {
        this.userManagementMapper = userManagementMapper;
        this.jdbc = jdbc;
    }

    public User newUser() {
        String suffix = UUID.randomUUID().toString().substring(0, 8);
        User user = new User();
        user.setUsername("u_" + suffix);
        user.setEmail(suffix + "@test.local");
        user.setPassword("not-a-real-hash");
        user.setNickname("测试用户");
        userManagementMapper.insertUser(user);
        return user;
    }

    public void stockInfo(String stockNumber, String name, String exchange) {
        jdbc.update("INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES (?, ?, ?)",
                stockNumber, name, exchange);
    }

    public void dailyBar(String stockNumber, String getTime, double open, double close) {
        jdbc.update("INSERT INTO stock_data_history (stock_number, get_time, open_price, close_price, highest_price, "
                        + "lowest_price, turnover) VALUES (?, ?::timestamp, ?, ?, ?, ?, 1000)",
                stockNumber, getTime, open, close, Math.max(open, close), Math.min(open, close));
    }

    public void tick(String stockNumber, String getTime, double price) {
        jdbc.update("INSERT INTO stock_data_realtime (stock_number, get_time, new_price, buy_vol, sell_vol, turnover_rate) "
                + "VALUES (?, ?::timestamp, ?, 100, 100, 0.1)", stockNumber, getTime, price);
    }
}
