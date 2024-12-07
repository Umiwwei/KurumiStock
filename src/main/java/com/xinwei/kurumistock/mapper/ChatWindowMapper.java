package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ChatWindow;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface ChatWindowMapper {
    @Select("select * from service")
    public List<ChatWindow> findAllChatWindow();
}
