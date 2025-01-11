package com.xinwei.kurumistock.model;

import lombok.Data;
import lombok.Getter;
import lombok.Setter;

@Data
public class WxNews {
    private long article_id;
    private String title;
    private String link;
    private String description;
    private String author;
    private String publish_date;
    private String fetch_date;
}
