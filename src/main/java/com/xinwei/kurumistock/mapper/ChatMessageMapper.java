package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ChatMessage;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface ChatMessageMapper {
    @Select("select * from service_message where message_id=#{message_id} order by send_time ASC")
    public List<ChatMessage> findByMessage(String message_id);
    @Insert("INSERT INTO service_message(message_id, sender, message, send_time) " +
            "VALUES(#{message_id}, #{sender}, #{message}, #{send_time})")
    public void insert(ChatMessage chatMessage);

}
