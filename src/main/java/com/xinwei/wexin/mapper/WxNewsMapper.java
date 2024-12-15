package com.xinwei.wexin.mapper;

import com.xinwei.wexin.model.WxNews;
import org.apache.ibatis.annotations.*;
import java.util.List;

@Mapper
public interface WxNewsMapper {

    @Select("SELECT * FROM rss_articles WHERE article_id = #{articleId}")
    WxNews findById(@Param("articleId") int articleId);

    @Select("SELECT * FROM rss_articles ORDER BY article_id DESC LIMIT 50")
    List<WxNews> findRecent50();

    @Insert("INSERT INTO rss_articles (title, link, description, author, publish_date, fetch_date) " +
            "VALUES (#{title}, #{link}, #{description}, #{author}, #{publishDate}, #{fetchDate})")
    @Options(useGeneratedKeys = true, keyProperty = "article_id")
    void insert(WxNews wxNews);

    @Update("UPDATE rss_articles SET title = #{title}, link = #{link}, description = #{description}, " +
            "author = #{author}, publish_date = #{publishDate}, fetch_date = #{fetchDate} " +
            "WHERE article_id = #{articleId}")
    void update(WxNews wxNews);

    @Delete("DELETE FROM rss_articles WHERE article_id = #{articleId}")
    void delete(@Param("articleId") int articleId);
}
