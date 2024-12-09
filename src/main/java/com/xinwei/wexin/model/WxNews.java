package com.xinwei.wexin.model;

import lombok.Getter;
import lombok.Setter;

@Getter
@Setter
public class WxNews {
    private int new_id;
    private String title;
    private String content;
    private String source;
    private String author;
    private String update_time;
    private String create_time;
    private String read_count;
}
