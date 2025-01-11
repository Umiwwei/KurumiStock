package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxNews;
import com.xinwei.kurumistock.service.WxNewsService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/wxnews")
public class WxNewsController {

    private final WxNewsService wxNewsService;

    @Autowired
    public WxNewsController(WxNewsService wxNewsService) {
        this.wxNewsService = wxNewsService;
    }

    @GetMapping("/get/{id}")
    public ResponseEntity<WxNews> getWxNewsById(@PathVariable("id") int id) {
        WxNews wxNews = wxNewsService.getWxNewsById(id);
        return ResponseEntity.ok(wxNews);
    }

    @GetMapping("/query")
    public ResponseEntity<List<WxNews>> getWxNews50() {
        List<WxNews> wxNewsList = wxNewsService.getWxNews50();
        return ResponseEntity.ok(wxNewsList);
    }

    @PostMapping("/add")
    public ResponseEntity<String> addWxNews(@RequestBody WxNews wxNews) {
        wxNewsService.addWxNews(wxNews);
        return ResponseEntity.ok("WxNews added successfully.");
    }

    @PutMapping("/update")
    public ResponseEntity<String> updateWxNews(@RequestBody WxNews wxNews) {
        wxNewsService.updateWxNews(wxNews);
        return ResponseEntity.ok("WxNews updated successfully.");
    }

    @DeleteMapping("/delete/{id}")
    public ResponseEntity<String> deleteWxNews(@PathVariable("id") int id) {
        wxNewsService.deleteWxNews(id);
        return ResponseEntity.ok("WxNews deleted successfully.");
    }
}
