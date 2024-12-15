package com.xinwei.wexin.model;

import lombok.Getter;
import lombok.Setter;

@Getter
@Setter
public class WxNews {
    private int article_id;
    private String title;
    private String link;
    private String description;
    private String author;
    private String publish_date;
    private String fetch_date;
}
