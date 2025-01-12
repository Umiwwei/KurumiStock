package com.xinwei.kurumistock.controller;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.service.UserService;
import lombok.Data;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RequestMapping
@RestController
public class testLogin {
    private static final Logger log = LoggerFactory.getLogger(testLogin.class);

    @CrossOrigin(origins = "http://localhost:5173")
    @RequestMapping("/login")
    @Data
    public static class LoginResponse {
        @JsonProperty("user_id")
        Integer userId;
        String name;
        String surname;
        String email;
        @JsonProperty("api_token")
        String token;
    }

    @Data
    public static class LoginRequest {
        String email;
        String password;
    }

    @Autowired
    UserService userService;

    @CrossOrigin(origins = "http://localhost:5173")
    @RequestMapping("/login")
    public ResponseEntity<LoginResponse> login(@RequestBody LoginRequest loginRequest) {
        log.info("loginRequest: {} {}", loginRequest.email, loginRequest.password);
        List<User> users = userService.getUsersByEmail(loginRequest.email);
        for (User user : users) {
            if (user.getPassword().equals(loginRequest.password)) {
                LoginResponse loginResponse = new LoginResponse();
                loginResponse.email = user.getEmail();
                loginResponse.userId = user.getUserId();
                loginResponse.name = user.getUsername();
                loginResponse.token = "4565454";
                loginResponse.surname = user.getUsername();
                return ResponseEntity.ok(loginResponse);
            }
        }
        return ResponseEntity.status(HttpStatus.UNAUTHORIZED).build();
    }
}
