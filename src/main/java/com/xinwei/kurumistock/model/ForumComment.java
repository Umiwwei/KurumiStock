package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("forum_comments")
public class ForumComment {
    private Integer commentId;
    private Integer postId;
    private Integer userId;
    private String content;
    private Integer parentCommentId;
    private Integer replyUserId;
    private Integer likeCount;
    private LocalDateTime createTime;
}