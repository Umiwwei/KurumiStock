package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.xinwei.kurumistock.mapper.CommentLikeMapper;
import com.xinwei.kurumistock.mapper.ForumCommentMapper;
import com.xinwei.kurumistock.model.CommentLike;
import com.xinwei.kurumistock.model.ForumComment;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/comments")
@CrossOrigin(origins = "http://localhost:5173")
public class ForumCommentController {

    @Autowired
    private ForumCommentMapper commentMapper;
    @Autowired
    private CommentLikeMapper commentLikeMapper;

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

    @PostMapping("/{commentId}/like")
    public String likeComment(
            @PathVariable Integer commentId,
            @RequestHeader("token") Integer userId
    ) {
        // 1. 查询是否已经点赞
        QueryWrapper<CommentLike> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("comment_id", commentId)
                .eq("user_id", userId);

        // 2. 检查是否已存在点赞记录
        CommentLike existingLike = commentLikeMapper.selectOne(queryWrapper);

        if (existingLike != null) {
            // 如果已经点赞，则取消点赞
            // 1. 删除点赞记录
            commentLikeMapper.delete(queryWrapper);

            // 2. 评论点赞数减1
            UpdateWrapper<ForumComment> updateWrapper = new UpdateWrapper<>();
            updateWrapper.eq("comment_id", commentId)
                    .setSql("like_count = GREATEST(like_count - 1, 0)");
            commentMapper.update(null, updateWrapper);

            return "取消评论点赞成功";
        } else {
            // 如果未点赞，则添加点赞
            // 1. 创建点赞记录
            CommentLike commentLike = new CommentLike();
            commentLike.setCommentId(commentId);
            commentLike.setUserId(userId);
            commentLikeMapper.insert(commentLike);

            // 2. 评论点赞数加1
            UpdateWrapper<ForumComment> updateWrapper = new UpdateWrapper<>();
            updateWrapper.eq("comment_id", commentId)
                    .setSql("like_count = like_count + 1");
            commentMapper.update(null, updateWrapper);

            return "评论点赞成功";
        }
    }
}