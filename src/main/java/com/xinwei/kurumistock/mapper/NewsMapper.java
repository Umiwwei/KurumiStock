package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.News;
import lombok.Data;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.*;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;




@Mapper
public interface NewsMapper extends BaseMapper<News> {

    // 获取所有新闻（按创建时间倒序）
    @Select("SELECT * FROM news ORDER BY create_time DESC")
    List<News> getAllNewsSorted();

    // 分页获取所有新闻（按创建时间倒序）
    @Select("SELECT * FROM news ORDER BY create_time DESC")
    IPage<News> getAllNewsPagedAndSorted(Page<News> page);

    // 根据类别获取新闻
    @Select("SELECT * FROM news WHERE category = #{category}")
    List<News> getNewsByCategory(String category);

    // 获取最近N天的新闻
    @Select("SELECT * FROM news WHERE create_time >= #{startDate}")
    List<News> getRecentNews(LocalDateTime startDate);

    // 获取阅读数最高的新闻
    @Select("SELECT * FROM news ORDER BY read_count DESC LIMIT #{limit}")
    List<News> getTopReadNews(int limit);

    // 根据推荐分数获取新闻
    @Select("SELECT * FROM news WHERE recommend_score >= #{minScore}")
    List<News> getNewsByRecommendScore(BigDecimal minScore);

    // 关键词搜索
    @Select("SELECT * FROM news WHERE title LIKE CONCAT('%', #{keywords}, '%') " +
            "OR content LIKE CONCAT('%', #{keywords}, '%') " +
            "OR keywords LIKE CONCAT('%', #{keywords}, '%')")
    List<News> searchNewsByKeywords(String keywords);

    // 按情感分类统计数量
    @Select("SELECT COUNT(*) FROM news WHERE sentiment = #{sentiment}")
    long countBySentiment(String sentiment);

    // 按作者获取新闻
    @Select("SELECT * FROM news WHERE author = #{author}")
    List<News> getNewsByAuthor(String author);

    // 按来源获取新闻
    @Select("SELECT * FROM news WHERE source = #{source}")
    List<News> getNewsBySource(String source);

    // 批量更新推荐分数
    @Update("<script>" +
            "UPDATE news SET recommend_score = #{score} " +
            "WHERE news_id IN " +
            "<foreach collection='newsIds' item='id' open='(' separator=',' close=')'>" +
            "#{id}" +
            "</foreach>" +
            "</script>")
    boolean batchUpdateRecommendScore(@Param("newsIds") List<Integer> newsIds, @Param("score") BigDecimal score);

    // 获取今日热点新闻
    @Select("SELECT * FROM news WHERE DATE(create_time) = CURDATE() " +
            "AND read_count > (SELECT AVG(read_count) FROM news WHERE DATE(create_time) = CURDATE())")
    List<News> getTodayHotNews();

    // 软删除新闻
    @Update("UPDATE news SET is_deleted = 1, update_time = #{updateTime} WHERE news_id = #{newsId}")
    boolean softDeleteNews(@Param("newsId") Integer newsId, @Param("updateTime") LocalDateTime updateTime);

    // 增加阅读计数
    @Update("UPDATE news SET read_count = read_count + 1 WHERE news_id = #{newsId}")
    boolean incrementReadCount(Integer newsId);

    // 自定义分页查询（支持多条件）
    @Select("<script>" +
            "SELECT * FROM news WHERE 1=1 " +
            "<if test='category != null'> AND category = #{category}</if>" +
            "<if test='sentiment != null'> AND sentiment = #{sentiment}</if>" +
            "<if test='source != null'> AND source = #{source}</if>" +
            "<if test='startDate != null'> AND create_time >= #{startDate}</if>" +
            "<if test='endDate != null'> AND create_time &lt;= #{endDate}</if>" +
            " ORDER BY create_time DESC" +
            "</script>")
    IPage<News> getNewsWithConditions(Page<News> page,
                                      @Param("category") String category,
                                      @Param("sentiment") String sentiment,
                                      @Param("source") String source,
                                      @Param("startDate") LocalDateTime startDate,
                                      @Param("endDate") LocalDateTime endDate);

    // 获取指定时间范围内的新闻统计
    @Select("SELECT COUNT(*) as count, category " +
            "FROM news " +
            "WHERE create_time BETWEEN #{startDate} AND #{endDate} " +
            "GROUP BY category")
    List<CategoryCount> getNewsCategoryStats(@Param("startDate") LocalDateTime startDate,
                                             @Param("endDate") LocalDateTime endDate);

    // 获取热门关键词
    @Select("SELECT keywords, COUNT(*) as count " +
            "FROM news " +
            "WHERE create_time >= #{startDate} " +
            "GROUP BY keywords " +
            "ORDER BY count DESC " +
            "LIMIT #{limit}")
    List<KeywordCount> getHotKeywords(@Param("startDate") LocalDateTime startDate, @Param("limit") int limit);
}

// 用于统计的辅助类
@Data
class CategoryCount {
    private String category;
    private Long count;
}

@Data
class KeywordCount {
    private String keyword;
    private Long count;
}
