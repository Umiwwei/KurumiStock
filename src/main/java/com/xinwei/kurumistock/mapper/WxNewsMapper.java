package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.WxNews;
import org.apache.ibatis.annotations.*;
import java.util.List;

@Mapper
public interface WxNewsMapper {

    // WxNews 的字段名是下划线形式，开启下划线转驼峰后不会自动映射，所以显式声明
    @Select("SELECT * FROM rss_articles WHERE article_id = #{articleId}")
    @Results(id = "wxNews", value = {
            @Result(column = "article_id", property = "article_id", javaType = Long.class),
            @Result(column = "publish_date", property = "publish_date"),
            @Result(column = "fetch_date", property = "fetch_date")
    })
    WxNews findById(@Param("articleId") int articleId);

    @Select("SELECT article_id, title, link, description, author, publish_date, fetch_date FROM rss_articles ORDER BY article_id DESC LIMIT 50")
    @ResultMap("wxNews")
    List<WxNews> findRecent50();

    @Insert("INSERT INTO rss_articles (title, link, description, author, publish_date, fetch_date) " +
            "VALUES (#{title}, #{link}, #{description}, #{author}, #{publish_date}, #{fetch_date})")
    @Options(useGeneratedKeys = true, keyProperty = "article_id", keyColumn = "article_id")
    void insert(WxNews wxNews);

    @Update("UPDATE rss_articles SET title = #{title}, link = #{link}, description = #{description}, " +
            "author = #{author}, publish_date = #{publish_date}, fetch_date = #{fetch_date} " +
            "WHERE article_id = #{article_id}")
    void update(WxNews wxNews);

    @Delete("DELETE FROM rss_articles WHERE article_id = #{articleId}")
    void delete(@Param("articleId") int articleId);
}
