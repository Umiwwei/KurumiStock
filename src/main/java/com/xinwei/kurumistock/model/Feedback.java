package com.xinwei.kurumistock.model;

import com.xinwei.kurumistock.security.UserOwned;



import java.time.LocalDateTime;

@UserOwned
public class Feedback {
    private int feedbackId;        // 主键
    private int userId;            // 用户 ID
    private String type;           // 类型 ('survey', 'complaint')
    private String content;        // 反馈内容
    private LocalDateTime createTime; // 创建时间

    // Getter 和 Setter
    public int getFeedbackId() {
        return feedbackId;
    }

    public void setFeedbackId(int feedbackId) {
        this.feedbackId = feedbackId;
    }

    public int getUserId() {
        return userId;
    }

    public void setUserId(int userId) {
        this.userId = userId;
    }

    public String getType() {
        return type;
    }

    public void setType(String type) {
        this.type = type;
    }

    public String getContent() {
        return content;
    }

    public void setContent(String content) {
        this.content = content;
    }

    public LocalDateTime getCreateTime() {
        return createTime;
    }

    public void setCreateTime(LocalDateTime createTime) {
        this.createTime = createTime;
    }
}

