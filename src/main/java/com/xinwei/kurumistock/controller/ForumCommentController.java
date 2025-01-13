package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;

import com.xinwei.kurumistock.mapper.ForumCommentMapper;
import com.xinwei.kurumistock.model.ForumComment;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/comments")
public class ForumCommentController {

    @Autowired
    private ForumCommentMapper commentMapper;

    // 获取某个帖子的所有评论
    @GetMapping("/post/{postId}")
    public List<ForumComment> getCommentsByPostId(@PathVariable Integer postId) {
        QueryWrapper<ForumComment> query = new QueryWrapper<>();
        query.eq("post_id", postId).orderByAsc("create_time");
        return commentMapper.selectList(query);
    }

    // 创建新评论
    @PostMapping
    public String createComment(@RequestBody ForumComment comment, @RequestHeader("token") Integer userId) {
        comment.setUserId(userId);
        commentMapper.insert(comment);
        return "Comment created successfully!";
    }
}