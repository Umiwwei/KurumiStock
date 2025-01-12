package com.xinwei.kurumistock.mapper;

import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface ChatFriendCheckMapper {
    @Insert("insert into friend_check(friendId,userId) values (#{friendId},#{userId})")
    public int addCheck(int friendId,int userId);
}
