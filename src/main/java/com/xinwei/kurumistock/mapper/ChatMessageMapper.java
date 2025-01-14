package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.ChatMessage;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper

public interface ChatMessageMapper extends BaseMapper<ChatMessage> {
    @Select("select * from friend_window_message where window_id=#{windowId}")
    public List<ChatMessage> getChatMessageByWindowId(String windowId);
}
