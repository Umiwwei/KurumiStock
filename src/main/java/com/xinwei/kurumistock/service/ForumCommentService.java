package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ForumCommentMapper;
import com.xinwei.kurumistock.model.ForumComment;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class ForumCommentService {
    @Autowired
    private ForumCommentMapper forumCommentMapper;

    public List<ForumComment> getCommentsByPostId(Integer postId) {
        return forumCommentMapper.selectCommentsWithUser(postId);
    }

    public boolean createComment(ForumComment comment) {
        return forumCommentMapper.insert(comment) > 0;
    }
}
