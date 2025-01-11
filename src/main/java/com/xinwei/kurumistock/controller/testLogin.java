package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserVerfiy;
import org.json.JSONObject;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RequestMapping
@RestController
public class testLogin {
    @CrossOrigin(origins = "http://localhost:5173")
    @RequestMapping("/login")
    public ResponseEntity<String> login() {
        System.out.println("login");
        JSONObject json = new JSONObject();
        json.put("name", "hasaci");
        json.put("surname", "surhasaci");
        json.put("email", "2106822150@qq.com");
        json.put("password","123123");
        json.put("api_token","4565454");
//        UserVerfiy user=UserVerfiy.builder()
//                .name("hasaci")
//                .surname("surhasaci")
//                .email("2106822150@qq.com")
//                .password("123123")
//                .api_token("4565454")
//                .build();
        return ResponseEntity.ok(json.toString());
    }
}
