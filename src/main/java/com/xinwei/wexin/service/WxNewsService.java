package com.xinwei.wexin.service;

import com.xinwei.wexin.mapper.WxNewsMapper;
import com.xinwei.wexin.model.WxNews;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;

@Service
public class WxNewsService {

    @Autowired
    private WxNewsMapper wxNewsMapper;

    public List<WxNews> getAll(){
        System.out.println("[wxNewsService] getAll]");
        return wxNewsMapper.getAllnews();
    }

    public WxNews getWxNewsById(int id) {
        return wxNewsMapper.findById(id);
    }
}
