package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.annotation.TableName;
import com.xinwei.kurumistock.model.ChatMessage;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
@TableName("friend_window_message")
public interface ChatMessageMapper {

}
