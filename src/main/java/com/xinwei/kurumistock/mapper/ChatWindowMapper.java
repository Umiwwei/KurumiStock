package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ChatWindow;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface ChatWindowMapper {
    @Select("select * from service")
    List<ChatWindow> findAllChatWindow();
    @Select("select * from service where user_id=#{id}")
    List<ChatWindow> findChatWindowByUserId(String id);
}
