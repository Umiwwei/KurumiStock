package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.mapper.UserPredictMapper;
import com.xinwei.kurumistock.model.RssArticles;
import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.model.UserPredict;
import com.xinwei.kurumistock.service.UserService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.*;

import java.util.List;
@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/users")
public class UserController {
    @Autowired
    private UserService userService;
    @Autowired
    private UserMapper userMapper;
    @Autowired
    private UserPredictMapper userPredictMapper;

    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping
    public List<User> getAllUsers() {
        return userService.getAllUsers();
    }
    // 完整资料只给本人和管理员（OwnershipInterceptor 校验路径里的 userId）；看别人用 /profiles
    @GetMapping("/{userId}")
    public User getUser (@PathVariable("userId") Integer id) {
        return userService.getUserById(id);
    }
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping
    public void createUser (@RequestBody User user) {
        userService.createUser (user);
    }
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/query")
    public ResponseEntity<Page<User>> queryUsers (@RequestParam(defaultValue = "") String username,
                                                  @RequestParam(defaultValue = "1") int page,
                                                  @RequestParam(defaultValue = "10") int size) {

        // 构建查询条件
        QueryWrapper<User> queryWrapper = new QueryWrapper<>();
        if (StringUtils.hasText(username)) {
            queryWrapper.like("username", username);
        }
        // 分页查询
        Page<User> pageResult = new Page<>(page, size);
        Page<User> result = userMapper.selectPage(pageResult, queryWrapper);

        return ResponseEntity.ok(result);
    }
    @RequestMapping("/set_predict")
    public  ResponseEntity<String> setPredict(@RequestBody UserPredict userPredict) {
        userPredictMapper.deleteTodayRecords(userPredict.getUserId(),userPredict.getStockNumber());
        userPredictMapper.insertUserPredict(userPredict.getStockNumber(),userPredict.getUserId(),userPredict.getDirection());
        return ResponseEntity.ok("ok");
    }
    @RequestMapping("/get_predict")
    public  ResponseEntity<UserPredict> getPredict(@RequestParam(defaultValue = "") String userId,
                                                   @RequestParam(defaultValue = "")String stockNumber,
                                                   @RequestParam(defaultValue = "")String time) {
        System.out.println(userId);
        System.out.println(stockNumber);
        System.out.println(time);
        return ResponseEntity.ok(userPredictMapper.getUserPredict(userId,stockNumber,time));
    }


}
