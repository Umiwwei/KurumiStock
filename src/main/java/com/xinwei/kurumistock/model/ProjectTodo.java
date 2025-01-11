package com.xinwei.kurumistock.model;

import java.sql.Time;
import java.util.Date;

import lombok.Data;

@Data
public class ProjectTodo {

    private Long id;

    private Long user_id;

    private String parent_Id;

    private String object_Id;

    private String title;

    private String content;

    private String type;

    private Date limit_Time;

    private Integer end_Tag;

    private Date begin_Time;

    private Date end_Time;

    private String status;

    private String creator;

    private String creator_Id;

    private Date create_Time;
}
