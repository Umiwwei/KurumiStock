package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.PostLike;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PostLikeMapper extends BaseMapper<PostLike> {
    // 可以添加自定义方法
}