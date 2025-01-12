package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper

public interface ChatFriendInfoMapper extends BaseMapper<ChatFriendInfo> {
    @Select("select  * from friend_window_info where userId=#{userId}")
    public List<ChatFriendInfo> getFriendInfoByUserId(String userId);
}
