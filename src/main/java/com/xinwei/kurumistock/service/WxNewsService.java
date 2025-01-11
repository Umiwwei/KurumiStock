package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.WxNewsMapper;
import com.xinwei.kurumistock.model.WxNews;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class WxNewsService {

    private final WxNewsMapper wxNewsMapper;

    @Autowired
    public WxNewsService(WxNewsMapper wxNewsMapper) {
        this.wxNewsMapper = wxNewsMapper;
    }

    public WxNews getWxNewsById(int articleId) {
        return wxNewsMapper.findById(articleId);
    }

    public List<WxNews> getWxNews50() {
        return wxNewsMapper.findRecent50();
    }

    public void addWxNews(WxNews wxNews) {
        wxNewsMapper.insert(wxNews);
    }

    public void updateWxNews(WxNews wxNews) {
        wxNewsMapper.update(wxNews);
    }

    public void deleteWxNews(int articleId) {
        wxNewsMapper.delete(articleId);
    }
}