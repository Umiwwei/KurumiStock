package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("forum_comments")
@UserOwned
public class ForumComment {
    @TableId(type = IdType.AUTO)
    private Integer commentId;
    private Integer postId;
    private Integer userId;
    private String content;
    private Integer parentCommentId;
    private Integer replyUserId;
    private Integer likeCount;
    private LocalDateTime createTime;
}