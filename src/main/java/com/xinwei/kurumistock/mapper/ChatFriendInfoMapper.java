package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.ChatFriendInfo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper

public interface ChatFriendInfoMapper extends BaseMapper<ChatFriendInfo> {
    @Select("select  * from friend_window_info where userId=#{userId}")
    public List<ChatFriendInfo> getFriendInfoByUserId(String userId);
    @Update("update friend_window_info set friendNickName=#{nickName} where friendId=#{friendId} and userId=#{userId}")
    public int updateFriendNickName(String nickName, int userId,int friendId);
    @Delete("delete from friend_window_info where friendId=#{friendId} and userId=#{userId}")
    public int deleteFriendInfo(int friendId, int userId);
    @Insert("insert into friend_window_info(friendId, userId, messageWindow) values (#{friendId}, #{userId}, #{messageWindow})")
    public int makeFriend(int userId, int friendId,int messageWindow);
    @Select("select exists (select 1 from friend_window_info where messageWindow = #{windowId} and userId = #{userId})")
    boolean isWindowMember(@Param("windowId") int windowId, @Param("userId") int userId);
    @Select("select coalesce(max(messageWindow), 0) from friend_window_info")
    public Integer getMaxWindow();

}
