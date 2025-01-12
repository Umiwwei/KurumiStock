package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ForumComment;
import com.xinwei.kurumistock.service.ForumCommentService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/comments")
public class ForumCommentController {
    @Autowired
    private ForumCommentService forumCommentService;

    @GetMapping("/{postId}")
    public ResponseEntity<List<ForumComment>> getComments(@PathVariable Integer postId) {
        List<ForumComment> comments = forumCommentService.getCommentsByPostId(postId);
        return ResponseEntity.ok(comments);
    }

    @PostMapping
    public ResponseEntity<Boolean> createComment(
            @RequestBody ForumComment comment,
            @RequestHeader("token") Integer userId
    ) {
        comment.setUserId(userId);
        boolean result = forumCommentService.createComment(comment);
        return ResponseEntity.ok(result);
    }
}