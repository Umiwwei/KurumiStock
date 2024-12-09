package com.xinwei.wexin.mapper;

import com.xinwei.wexin.model.WxNews;
import org.apache.ibatis.annotations.*;
import org.mybatis.spring.annotation.MapperScan;

import java.util.List;

@Mapper
@MapperScan("com.xinwei.wexin.mapper")
public interface WxNewsMapper {

    @Select("SELECT * FROM news")
    List<WxNews> getAllnews();

    @Select("SELECT * FROM news WHERE id = #{news_id}")
    WxNews findById(@Param("news_id") int id);
}
