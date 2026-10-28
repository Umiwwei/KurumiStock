package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import lombok.Data;
import lombok.NoArgsConstructor;
import lombok.AllArgsConstructor;
import java.time.LocalDateTime;

@Data
@NoArgsConstructor
@AllArgsConstructor
@UserOwned
public class Article {
    @TableId(type = IdType.AUTO)
    private Integer articleId;
    private Integer userId;
    private String title;
    private String content;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    private String status;  // 'draft', 'published', 'deleted'
}