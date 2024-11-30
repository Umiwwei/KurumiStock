package com.xinwei.kurumistock.controller;

import org.springframework.web.bind.annotation.CrossOrigin;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RequestMapping
@RestController
public class testLogin {
    @CrossOrigin(origins = "http://localhost:5173")
    @RequestMapping("/login")
    public String login() {
    System.out.println("login");
    return "login";
}
}
