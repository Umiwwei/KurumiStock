package com.xinwei.kurumistock.security;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * 登录与令牌校验。返回体字段沿用前端 auth store 的约定（api_token、user_id 等）。
 */
@RestController
public class AuthController {

    private final AuthService authService;
    private final UserMapper userMapper;

    public AuthController(AuthService authService, UserMapper userMapper) {
        this.authService = authService;
        this.userMapper = userMapper;
    }

    public record LoginRequest(String email, String password) {
    }

    public record RegisterRequest(String username, String email, String password) {
    }

    public record LoginResponse(@JsonProperty("api_token") String apiToken,
                                @JsonProperty("user_id") int userId,
                                String name,
                                String surname,
                                String email,
                                boolean admin) {
    }

    @PostMapping("/login")
    public LoginResponse login(@RequestBody LoginRequest request) {
        return authService.loginByEmail(request.email(), request.password());
    }

    @PostMapping("/register")
    public LoginResponse register(@RequestBody RegisterRequest request) {
        return authService.register(request.username(), request.email(), request.password());
    }

    /** 前端每次切换路由时调用，确认令牌仍然有效并返回最新的用户信息。 */
    @PostMapping("/verify_token")
    public LoginResponse verify() {
        User user = userMapper.findById(CurrentUser.id());
        if (user == null) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        }
        return authService.responseFor(user);
    }
}
