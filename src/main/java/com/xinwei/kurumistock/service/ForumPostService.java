package com.xinwei.kurumistock.service;


import com.xinwei.kurumistock.mapper.ForumPostMapper;
import com.xinwei.kurumistock.model.ForumPost;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;


@Service
public class ForumPostService {
    @Autowired
    private ForumPostMapper forumPostMapper;

    public List<ForumPost> getPosts(String category) {
        return forumPostMapper.selectPostsWithUser(category);
    }

    public ForumPost getPostById(Integer postId) {
        return forumPostMapper.selectById(postId);
    }

    public boolean createPost(ForumPost post) {
        return forumPostMapper.insert(post) > 0;
    }

    public boolean updatePost(ForumPost post) {
        return forumPostMapper.updateById(post) > 0;
    }
}
