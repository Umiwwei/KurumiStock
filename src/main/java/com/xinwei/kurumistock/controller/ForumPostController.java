package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;

import com.xinwei.kurumistock.mapper.ForumPostMapper;
import com.xinwei.kurumistock.model.ForumPost;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/posts")
@CrossOrigin(origins = "http://localhost:5173")
public class ForumPostController {

    @Autowired
    private ForumPostMapper postMapper;

    // 获取帖子列表（按分类）
    @GetMapping
    public List<ForumPost> getPostsByCategory(@RequestParam String category) {
        QueryWrapper<ForumPost> query = new QueryWrapper<>();
        query.eq("category", category).orderByDesc("create_time");
        return postMapper.selectList(query);
    }

    // 获取所有帖子列表
    @GetMapping("/all")
    public List<ForumPost> getAllPosts() {
        return postMapper.selectList(null); // selectList(null) 表示不加任何过滤条件
    }

    // 获取特定 ID 的帖子
    @GetMapping("/{postId}")
    public ForumPost getPostById(@PathVariable Integer postId) {
        return postMapper.selectById(postId);
    }

    // 创建新帖子
    @PostMapping
    public String createPost(@RequestBody ForumPost post, @RequestHeader("token") Integer userId) {
        post.setUserId(userId);
        postMapper.insert(post);
        return "Post created successfully!";
    }
}