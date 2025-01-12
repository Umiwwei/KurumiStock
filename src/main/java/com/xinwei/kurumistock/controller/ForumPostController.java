package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ForumPost;
import com.xinwei.kurumistock.service.ForumPostService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/posts")
public class ForumPostController {
    @Autowired
    private ForumPostService forumPostService;

    @GetMapping("/list")
    public ResponseEntity<List<ForumPost>> listPosts(
            @RequestParam(required = false) String category
    ) {
        List<ForumPost> posts = forumPostService.getPosts(category);
        return ResponseEntity.ok(posts);
    }

    @GetMapping("/{postId}")
    public ResponseEntity<ForumPost> getPost(@PathVariable Integer postId) {
        ForumPost post = forumPostService.getPostById(postId);
        return ResponseEntity.ok(post);
    }

    @PostMapping
    public ResponseEntity<Boolean> createPost(
            @RequestBody ForumPost post,
            @RequestHeader("token") Integer userId
    ) {
        post.setUserId(userId);
        boolean result = forumPostService.createPost(post);
        return ResponseEntity.ok(result);
    }
}