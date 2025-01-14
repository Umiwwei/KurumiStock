package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.model.User;
import org.json.JSONObject;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RequestMapping
@RestController
public class testLogin {
    @Autowired
    private UserMapper userMapper;


    @CrossOrigin(origins = "http://localhost:5173")
    @RequestMapping("/login")
    public ResponseEntity<String> login(@RequestBody String input) {
        System.out.println("login");
        JSONObject loginUser = new JSONObject(input);
        System.out.println(loginUser.getString("email"));

        User user = userMapper.findByEmail(loginUser.getString("email"));
        if (user == null) {
            return ResponseEntity.ok("");
        }
        System.out.println("校验密码");
        if (user.getPassword().equals( loginUser.getString("password"))) {
            JSONObject json = new JSONObject();
            json.put("name", "hasaci");
            json.put("surname", "surhasaci");
            json.put("email", "2106822150@qq.com");
            json.put("password", "123123");
            json.put("api_token", user.getUserId());
            System.out.println(json.toString());
            return ResponseEntity.ok(json.toString());
        } else {
            return ResponseEntity.ok("");

        }
    }
}
