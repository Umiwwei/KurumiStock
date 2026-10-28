package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.model.User;
import org.springframework.http.HttpStatus;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;

/**
 * 用户公开资料：论坛作者、好友、好友申请人等场景展示别人的信息用。
 * 只返回公开字段；邮箱、登录时间等完整资料走 /users/{userId}，只有本人和管理员能看。
 */
@RestController
@RequestMapping("/profiles")
public class ProfileController {

    private static final String PUBLIC_COLUMNS = "user_id, username, nickname, avatar_url";
    private static final int MAX_IDS = 200;
    private static final int MAX_PAGE_SIZE = 50;

    private final UserMapper userMapper;

    public ProfileController(UserMapper userMapper) {
        this.userMapper = userMapper;
    }

    public record PublicProfile(Integer userId, String username, String nickname, String avatarUrl) {
        static PublicProfile of(User user) {
            return new PublicProfile(user.getUserId(), user.getUsername(), user.getNickname(), user.getAvatarUrl());
        }
    }

    @GetMapping("/{id}")
    public PublicProfile get(@PathVariable int id) {
        User user = userMapper.selectOne(new QueryWrapper<User>().select(PUBLIC_COLUMNS).eq("user_id", id));
        if (user == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "用户不存在");
        }
        return PublicProfile.of(user);
    }

    /** 批量查询，例如论坛列表一次取所有作者。 */
    @GetMapping
    public List<PublicProfile> list(@RequestParam List<Integer> ids) {
        if (ids.isEmpty()) {
            return List.of();
        }
        if (ids.size() > MAX_IDS) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "一次最多查询 " + MAX_IDS + " 个用户");
        }
        return userMapper.selectList(new QueryWrapper<User>().select(PUBLIC_COLUMNS).in("user_id", ids))
                .stream().map(PublicProfile::of).toList();
    }

    /** 按用户名搜索，添加好友时用。 */
    @GetMapping("/search")
    public Page<PublicProfile> search(@RequestParam(defaultValue = "") String username,
                                      @RequestParam(defaultValue = "1") int page,
                                      @RequestParam(defaultValue = "10") int size) {
        QueryWrapper<User> query = new QueryWrapper<User>().select(PUBLIC_COLUMNS).orderByAsc("user_id");
        if (StringUtils.hasText(username)) {
            query.like("username", username);
        }
        Page<User> users = userMapper.selectPage(new Page<>(Math.max(page, 1), Math.clamp(size, 1, MAX_PAGE_SIZE)), query);
        Page<PublicProfile> result = new Page<>(users.getCurrent(), users.getSize(), users.getTotal());
        result.setRecords(users.getRecords().stream().map(PublicProfile::of).toList());
        return result;
    }
}
