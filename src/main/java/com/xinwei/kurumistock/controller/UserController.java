package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.service.UserService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;
import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/users")
public class UserController {
    @Autowired
    private UserService userService;
    @GetMapping
    public List<User> getAllUsers() {
        return userService.getAllUsers();
    }
    @RequestMapping("/{id}")
    public User getUser (@PathVariable Integer id) {
        return userService.getUserById(id);
    }
    @PostMapping
    public void createUser (@RequestBody User user) {
        userService.createUser (user);
    }
}
