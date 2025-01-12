package com.xinwei.kurumistock.model;

import java.util.Date;

import lombok.Data;

@Data
public class ProjectTodo {

    private Long id;

    private Long userId;

    private String parentId;

    private String objectId;

    private String title;

    private String content;

    private String type;

    private Date limitTime;

    private Integer endTag;

    private Date beginTime;

    private Date endTime;

    private String status;

    private String creator;

    private String creatorId;

    private Date createTime;
}
