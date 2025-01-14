package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.FriendCheck;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface ChatFriendCheckMapper {
    @Insert("insert into friend_check(friendId,userId) values (#{friendId},#{userId})")
    public int addCheck(int friendId,int userId);
    @Select("select * from friend_check where friendId=#{userId} and checkStatue is NULL")
    public List<FriendCheck> getCheckList(String  userId);
    @Update("update friend_check set checkStatue = '同意' where userId=#{userId} and friendId=#{friendId} and checkStatue is NULL")
    public int ackCheck(int userId, int friendId);

    @Update("update friend_check set checkStatue ='拒绝' where userId=#{userId} and friendId=#{friendId} and checkStatue is NULL")
    public int deleteCheck(int userId, int friendId);

}
