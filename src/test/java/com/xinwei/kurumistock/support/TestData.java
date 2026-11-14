package com.xinwei.kurumistock.support;

import com.xinwei.kurumistock.mapper.UserManagementMapper;
import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.GrantScope;
import com.xinwei.kurumistock.agent.AgentTaskGrantModels.TaskGrant;
import com.xinwei.kurumistock.security.AgentDelegationService;
import com.xinwei.kurumistock.security.AgentTaskGrantService;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.UUID;

/** 测试数据构造：每次生成不冲突的用户名和邮箱。 */
@Component
public class TestData {

    private static final ZoneId SHANGHAI = ZoneId.of("Asia/Shanghai");
    private static final DateTimeFormatter LOCAL = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private final UserManagementMapper userManagementMapper;
    private final JdbcTemplate jdbc;
    private final AgentDelegationService delegations;
    private final JwtDecoder loginDecoder;
    private final AgentTaskGrantService taskGrants;

    public TestData(UserManagementMapper userManagementMapper, JdbcTemplate jdbc,
                    AgentDelegationService delegations, JwtDecoder loginDecoder, AgentTaskGrantService taskGrants) {
        this.taskGrants = taskGrants;
        this.userManagementMapper = userManagementMapper;
        this.jdbc = jdbc;
        this.delegations = delegations;
        this.loginDecoder = loginDecoder;
    }

    public String delegate(String loginToken) {
        return delegations.issue(loginDecoder.decode(loginToken)).token();
    }

    /** 用登录令牌换一个委托，再用委托换任务授权（和线上流程一样），返回授权和第一枚任务令牌。 */
    public TaskGrant taskGrant(String loginToken, String taskId) {
        var delegation = delegations.decoder().decode(delegate(loginToken));
        return taskGrants.exchange(delegation, taskId, java.util.EnumSet.of(GrantScope.read, GrantScope.memory));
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

    /**
     * market_bar_1d 里的一根日线。time 是 Asia/Shanghai 本地时间（{@code app.marketdata.zone} 的默认值），
     * 只写日期时按 15:00 收盘；交易日期取 UTC 日期，A 股的收盘时间和本地日期是同一天。
     */
    public void dailyBar(String stockNumber, String time, double open, double close) {
        Instant closeTs = local(time.length() == 10 ? time + " 15:00:00" : time);
        jdbc.update("INSERT INTO market_bar_1d (symbol, trade_date, open, high, low, close, volume, turnover, trade_count, "
                        + "open_ts, open_seq, close_ts, close_seq) VALUES (?, ?::date, ?, ?, ?, ?, 1000, ? * 1000, 1, "
                        + "?::timestamptz - interval '5 hours', 1, ?::timestamptz, 2)",
                stockNumber, LocalDate.ofInstant(closeTs, ZoneOffset.UTC).toString(), open, Math.max(open, close),
                Math.min(open, close), close, close, closeTs.toString(), closeTs.toString());
    }

    /**
     * 一笔成交：写进 market_bar_1m（这一分钟的收盘价）和 latest_quote（只往前走）。time 是 Asia/Shanghai 本地时间。
     */
    public void tick(String stockNumber, String time, double price) {
        Instant ts = local(time);
        jdbc.update("INSERT INTO market_bar_1m AS b (symbol, bucket, open, high, low, close, volume, turnover, trade_count, "
                        + "open_ts, open_seq, close_ts, close_seq) "
                        + "VALUES (?, date_trunc('minute', ?::timestamptz, 'UTC'), ?, ?, ?, ?, 100, ? * 100, 1, ?::timestamptz, 1, ?::timestamptz, 1) "
                        + "ON CONFLICT (symbol, bucket) DO UPDATE SET close = EXCLUDED.close, "
                        + "high = GREATEST(b.high, EXCLUDED.high), low = LEAST(b.low, EXCLUDED.low)",
                stockNumber, ts.toString(), price, price, price, price, price, ts.toString(), ts.toString());
        jdbc.update("INSERT INTO latest_quote (symbol, ts, seq, price, size, source) VALUES (?, ?::timestamptz, 1, ?, 100, 'test') "
                + "ON CONFLICT (symbol) DO UPDATE SET price = EXCLUDED.price, ts = EXCLUDED.ts "
                + "WHERE latest_quote.ts < EXCLUDED.ts", stockNumber, ts.toString(), price);
    }

    private static Instant local(String time) {
        return LocalDateTime.parse(time.length() == 16 ? time + ":00" : time, LOCAL).atZone(SHANGHAI).toInstant();
    }

    /** latest_quote 里一只股票的最新价（市价单和撮合的价格来源）。 */
    public void quote(String symbol, String price) {
        jdbc.update("INSERT INTO latest_quote (symbol, ts, seq, price, size, source) VALUES (?, now(), 1, ?::numeric, 100, 'test') "
                + "ON CONFLICT (symbol) DO UPDATE SET price = EXCLUDED.price, ts = EXCLUDED.ts, update_time = now()", symbol, price);
    }

    /** 给用户开资产账户，带期初流水（余额列和流水合计对得上）。 */
    public void asset(int userId, String balance) {
        jdbc.update("INSERT INTO user_assets (user_id, account_balance, total_assets, position_value, create_time) "
                + "VALUES (?, ?::numeric, ?::numeric, 0, now())", userId, balance, balance);
        jdbc.update("INSERT INTO account_ledger (user_id, entry_type, amount, balance_after, frozen_after) "
                + "VALUES (?, 'opening', ?::numeric, ?::numeric, 0)", userId, balance, balance);
    }

    /** 给用户一笔持仓。 */
    public void position(int userId, String symbol, String quantity, String entryPrice) {
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) "
                + "VALUES (?, ?, ?::numeric, ?::numeric, now(), 'open')", userId, symbol, quantity, entryPrice);
    }
}
