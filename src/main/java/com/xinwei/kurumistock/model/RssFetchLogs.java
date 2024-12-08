package com.xinwei.kurumistock.model;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("rss_fetch_logs")
public class RssFetchLogs {
    @TableId(type = IdType.AUTO)
    private Long logId;
    private Integer sourceId;
    private LocalDateTime fetchTime;
    private String status;
    private Integer articlesFetched;
    private String errorMessage;
    private Integer executionTimeMs;
}