package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("forum_posts")
@UserOwned
public class ForumPost {
    @TableId(type = IdType.AUTO)
    private Integer postId;
    private Integer userId;
    private String title;
    private String content;
    private String category;
    private String tags;
    private Integer viewCount;
    private Integer commentCount;
    private Integer likeCount;
    private LocalDateTime createTime;
    private LocalDateTime lastReplyTime;
    private String status;
}