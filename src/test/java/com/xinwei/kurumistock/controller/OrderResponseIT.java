package com.xinwei.kurumistock.controller;

import com.jayway.jsonpath.JsonPath;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 下单接口返回订单对象（不再是字符串 "ok"）：字段和数据库里的订单一致，限价单的挂单 ID 能用来撤单。 */
class OrderResponseIT extends IntegrationTest {

    private static final String STOCK = "ORDR01";

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    MockMvc mvc;
    int userId;
    String token;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        userId = data.newUser().getUserId();
        token = tokenService.issue(userId, "trader", false);
        data.asset(userId, "10000.00");
        data.quote(STOCK, "10.00");
    }

    private ResultActions order(String type, String body) throws Exception {
        return mvc.perform(post("/api/orders/" + type).header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON).content(body));
    }

    @Test
    void marketOrderReturnsTheFilledOrder() throws Exception {
        String body = order("market", """
                {"symbol":"%s","quantity":100,"side":"BUY"}""".formatted(STOCK))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.orderType").value("market"))
                .andExpect(jsonPath("$.side").value("buy"))
                .andExpect(jsonPath("$.symbol").value(STOCK))
                .andExpect(jsonPath("$.quantity").value(100))
                .andExpect(jsonPath("$.price").value(10.0))
                .andExpect(jsonPath("$.limitPrice").doesNotExist())
                .andExpect(jsonPath("$.pendingOrderId").doesNotExist())
                .andExpect(jsonPath("$.status").value("executed"))
                .andExpect(jsonPath("$.createTime").isString())
                .andReturn().getResponse().getContentAsString();

        Map<String, Object> row = jdbc.queryForMap(
                "SELECT order_id, status, order_type, side, price FROM trade_orders WHERE user_id = ?", userId);
        assertThat(JsonPath.<Integer>read(body, "$.orderId")).isEqualTo(row.get("order_id"));
        assertThat(row.get("status")).isEqualTo("EXECUTED");
        assertThat(row.get("order_type")).isEqualTo("MARKET");
        assertThat((BigDecimal) row.get("price")).isEqualByComparingTo("10.00");
    }

    @Test
    void limitOrderReturnsThePendingOrderAndItsIdCancels() throws Exception {
        String body = order("limit", """
                {"symbol":"%s","quantity":50,"side":"buy","expectedPrice":9.5}""".formatted(STOCK))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.orderType").value("limit"))
                .andExpect(jsonPath("$.side").value("buy"))
                .andExpect(jsonPath("$.symbol").value(STOCK))
                .andExpect(jsonPath("$.quantity").value(50))
                .andExpect(jsonPath("$.limitPrice").value(9.5))
                .andExpect(jsonPath("$.price").doesNotExist())
                .andExpect(jsonPath("$.status").value("pending"))
                .andExpect(jsonPath("$.createTime").isString())
                .andReturn().getResponse().getContentAsString();

        int orderId = JsonPath.read(body, "$.orderId");
        int pendingOrderId = JsonPath.read(body, "$.pendingOrderId");
        assertThat(jdbc.queryForObject("SELECT pending_order_id FROM trade_orders WHERE order_id = ?", Integer.class, orderId))
                .isEqualTo(pendingOrderId);
        assertThat(jdbc.queryForObject("SELECT user_id FROM pending_orders WHERE pending_order_id = ?", Integer.class,
                pendingOrderId)).isEqualTo(userId);

        mvc.perform(delete("/api/pending-orders/" + pendingOrderId).header("Authorization", "Bearer " + token))
                .andExpect(status().isOk());
    }
}
