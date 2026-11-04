package com.xinwei.kurumistock.security;

import com.jayway.jsonpath.JsonPath;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.util.UUID;

import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 认证与数据归属的边界：未登录 401，访问别人的数据或管理接口 403。 */
class SecurityIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;

    MockMvc mvc;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
    }

    record Account(int userId, String email, String token) {
    }

    private Account register(String password) throws Exception {
        String suffix = UUID.randomUUID().toString().substring(0, 8);
        String email = suffix + "@test.local";
        String body = mvc.perform(post("/register").contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"username":"u_%s","email":"%s","password":"%s"}""".formatted(suffix, email, password)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.admin").value(false))
                .andReturn().getResponse().getContentAsString();
        return new Account(JsonPath.read(body, "$.user_id"), email, JsonPath.read(body, "$.api_token"));
    }

    @Test
    void loginChecksPassword() throws Exception {
        Account account = register("correct-horse");

        mvc.perform(post("/login").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"%s\",\"password\":\"correct-horse\"}".formatted(account.email())))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.user_id").value(account.userId()))
                .andExpect(jsonPath("$.api_token").isString());

        mvc.perform(post("/login").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"%s\",\"password\":\"wrong-password\"}".formatted(account.email())))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void registerRejectsShortPasswordAndDuplicates() throws Exception {
        mvc.perform(post("/register").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"username\":\"shorty\",\"email\":\"shorty@test.local\",\"password\":\"123\"}"))
                .andExpect(status().isBadRequest());

        Account account = register("long-enough");
        mvc.perform(post("/register").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"username\":\"another\",\"email\":\"%s\",\"password\":\"long-enough\"}".formatted(account.email())))
                .andExpect(status().isConflict());
    }

    @Test
    void browserCanReadTraceIdAcrossOrigins() throws Exception {
        mvc.perform(get("/api/feedback/user/1").header("Origin", "http://localhost:5173"))
                .andExpect(header().string("Access-Control-Expose-Headers", "X-Trace-Id"));
    }

    @Test
    void requestsWithoutValidTokenAreRejected() throws Exception {
        mvc.perform(get("/api/feedback/user/1")).andExpect(status().isUnauthorized());
        mvc.perform(post("/verify_token")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/feedback/user/1").header("Authorization", "Bearer not-a-jwt"))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void verifyTokenReturnsCurrentUser() throws Exception {
        Account account = register("long-enough");
        mvc.perform(post("/verify_token").header("Authorization", "Bearer " + account.token()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.user_id").value(account.userId()))
                .andExpect(jsonPath("$.email").value(account.email()));
    }

    @Test
    void userCanOnlyReadOwnData() throws Exception {
        Account alice = register("long-enough");
        Account bob = register("long-enough");

        mvc.perform(get("/api/feedback/user/" + alice.userId()).header("Authorization", "Bearer " + alice.token()))
                .andExpect(status().isOk());
        mvc.perform(get("/api/feedback/user/" + bob.userId()).header("Authorization", "Bearer " + alice.token()))
                .andExpect(status().isForbidden());
        mvc.perform(get("/api/trade-records/user/" + bob.userId()).header("Authorization", "Bearer " + alice.token()))
                .andExpect(status().isForbidden());
    }

    @Test
    void userCannotPlaceOrdersForOthers() throws Exception {
        Account alice = register("long-enough");
        Account bob = register("long-enough");

        mvc.perform(post("/api/orders/market").header("Authorization", "Bearer " + alice.token())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"userId":%d,"symbol":"000001","quantity":100,"side":"buy"}""".formatted(bob.userId())))
                .andExpect(status().isForbidden());
    }

    @Test
    void adminRoutesRequireAdminRole() throws Exception {
        Account user = register("long-enough");
        String adminToken = tokenService.issue(user.userId(), "admin-in-test", true);

        mvc.perform(get("/users").header("Authorization", "Bearer " + user.token()))
                .andExpect(status().isForbidden());
        mvc.perform(get("/api/v1/user-management").header("Authorization", "Bearer " + user.token()))
                .andExpect(status().isForbidden());

        mvc.perform(get("/users").header("Authorization", "Bearer " + adminToken))
                .andExpect(status().isOk());
        mvc.perform(get("/api/feedback/user/999999").header("Authorization", "Bearer " + adminToken))
                .andExpect(status().isOk());
    }
}
