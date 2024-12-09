package com.xinwei.wexin.controller;

import com.xinwei.wexin.model.WxNews;
import com.xinwei.wexin.service.WxNewsService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/wx/news")
public class WxNewsController {
    @Autowired
    private WxNewsService wxNewsService;

    @PostMapping("/getnews")
    public List<WxNews> getAll(){
        return wxNewsService.getAll();
    }
    @PostMapping("/getbyid")
    public WxNews getnews(@RequestBody WxNews wxNews) {
        WxNews news=wxNewsService.getWxNewsById(wxNews.getNew_id());
        return news;
    }
}
