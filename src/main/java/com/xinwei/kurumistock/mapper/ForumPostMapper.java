package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.ForumPost;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.List;

@Mapper
public interface ForumPostMapper extends BaseMapper<ForumPost> {
    // 可以添加自定义查询方法
    List<ForumPost> selectPostsWithUser(@Param("category") String category);
}