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

    /** latest_quote 里一只股票的最新价（市价单和撮合的价格来源）。 */
    public void quote(String symbol, String price) {
        jdbc.update("INSERT INTO latest_quote (symbol, ts, seq, price, size, source) VALUES (?, now(), 1, ?::numeric, 100, 'test') "
                + "ON CONFLICT (symbol) DO UPDATE SET price = EXCLUDED.price, ts = EXCLUDED.ts", symbol, price);
    }

    /** 给用户开资产账户。 */
    public void asset(int userId, String balance) {
        jdbc.update("INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, create_time) "
                + "VALUES (?, ?::numeric, ?::numeric, 0, now())", userId, balance, balance);
    }

    /** 给用户一笔持仓。 */
    public void position(int userId, String symbol, String quantity, String entryPrice) {
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) "
                + "VALUES (?, ?, ?::numeric, ?::numeric, now(), 'open')", userId, symbol, quantity, entryPrice);
    }
}
