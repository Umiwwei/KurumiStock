package com.xinwei.kurumistock.controller;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;

import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.mapper.ForumPostMapper;
import com.xinwei.kurumistock.mapper.PostLikeMapper;
import com.xinwei.kurumistock.model.ForumPost;
import com.xinwei.kurumistock.model.PostLike;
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


    @Autowired
    PostLikeMapper postLikeMapper;

    @PostMapping("/{postId}/like")
    public String likePost(@PathVariable Integer postId, @RequestHeader("token") Integer userId) {
        // 1. 首先查询是否已经点赞
        QueryWrapper<PostLike> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("post_id", postId).eq("user_id", userId);


        // 2. 检查是否已存在点赞记录
        PostLike existingLike = postLikeMapper.selectOne(queryWrapper);

        if (existingLike != null) {
            // 如果已经点赞，则取消点赞
            // 1. 删除点赞记录
            postLikeMapper.delete(queryWrapper);

            // 2. 帖子点赞数减1
            UpdateWrapper<ForumPost> updateWrapper = new UpdateWrapper<>();
            updateWrapper.eq("post_id", postId)
                    .setSql("like_count = like_count - 1");
            postMapper.update(null, updateWrapper);

            return "取消点赞成功";
        } else {
            // 如果未点赞，则添加点赞
            // 1. 创建点赞记录
            PostLike postLike = new PostLike();
            postLike.setPostId(postId);
            postLike.setUserId(userId);
            postLikeMapper.insert(postLike);

            // 2. 帖子点赞数加1
            UpdateWrapper<ForumPost> updateWrapper = new UpdateWrapper<>();
            updateWrapper.eq("post_id", postId)
                    .setSql("like_count = like_count + 1");
            postMapper.update(null, updateWrapper);

            return "点赞成功";
        }
    }

    @GetMapping("/user/{userId}")
    public IPage<ForumPost> getUserPostsPaged(
            @PathVariable Integer userId,
            @RequestParam(defaultValue = "1") Integer page,
            @RequestParam(defaultValue = "10") Integer size
    ) {
        // 创建分页对象
        Page<ForumPost> pageRequest = new Page<>(page, size);

        // 创建查询条件
        QueryWrapper<ForumPost> queryWrapper = new QueryWrapper<>();
        queryWrapper.eq("user_id", userId)
                .orderByDesc("create_time");

        // 执行分页查询
        return postMapper.selectPage(pageRequest, queryWrapper);
    }

}