package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.Article;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface ArticleMapper {

    @Select("SELECT * FROM user_articles WHERE user_id = #{userId} AND status != 'deleted'")
    @Results({
            @Result(column = "article_id", property = "articleId"),
            @Result(column = "user_id", property = "userId"),
            @Result(column = "title", property = "title"),
            @Result(column = "content", property = "content"),
            @Result(column = "create_time", property = "createTime"),
            @Result(column = "update_time", property = "updateTime"),
            @Result(column = "status", property = "status")
    })
    List<Article> findByUserId(@Param("userId") Integer userId);

    @Insert("INSERT INTO user_articles(user_id, title, content, status) " +
            "VALUES(#{userId}, #{title}, #{content}, #{status})")
    @Options(useGeneratedKeys = true, keyProperty = "articleId")
    int insertArticle(Article article);

    @Update("UPDATE user_articles SET " +
            "title = #{article.title}, " +
            "content = #{article.content}, " +
            "status = #{article.status} " +
            "WHERE article_id = #{articleId} AND user_id = #{userId}")
    int updateArticle(@Param("articleId") Integer articleId, @Param("userId") Integer userId, @Param("article") Article article);

    @Delete("DELETE FROM user_articles WHERE article_id = #{articleId} AND user_id = #{userId}")
    int deleteArticle(@Param("articleId") Integer articleId, @Param("userId") Integer userId);

    @Select("SELECT * FROM user_articles WHERE article_id = #{articleId}")
    Article findById(@Param("articleId") Integer articleId);
}