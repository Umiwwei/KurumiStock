package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.Feedback;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface FeedbackMapper {

    // 获取所有反馈
    @Select("SELECT * FROM feedback")
    @Results({
            @Result(column = "feedback_id", property = "feedbackId"),  // 映射反馈ID
            @Result(column = "user_id", property = "userId"),          // 映射用户ID
            @Result(column = "type", property = "type"),                // 映射反馈类型
            @Result(column = "content", property = "content"),          // 映射反馈内容
            @Result(column = "create_time", property = "createTime")    // 映射反馈时间
    })
    List<Feedback> findAll();

    // 根据用户ID获取所有反馈
    @Select("SELECT * FROM feedback WHERE user_id = #{userId}")
    @Results({
            @Result(column = "feedback_id", property = "feedbackId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "type", property = "type"),
            @Result(column = "content", property = "content"),
            @Result(column = "create_time", property = "createTime")
    })
    List<Feedback> findByUserId(int userId);

    // 添加反馈
    @Insert("INSERT INTO feedback (user_id, type, content, create_time) " +
            "VALUES (#{userId}, #{type}, #{content}, #{createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "feedbackId")
    int save(Feedback feedback);

    // 更新反馈
    @Update("UPDATE feedback SET type = #{type}, content = #{content}, create_time = #{createTime} " +
            "WHERE feedback_id = #{feedbackId} AND user_id = #{userId}")
    int update(Feedback feedback);

    // 删除反馈
    @Delete("DELETE FROM feedback WHERE feedback_id = #{feedbackId} AND user_id = #{userId}")
    int delete(@Param("feedbackId") int feedbackId, @Param("userId") int userId);

    @Select("SELECT feedback_id, user_id, type, content, create_time FROM feedback WHERE feedback_id = #{feedbackId}")
    Feedback findById(int feedbackId);
}
