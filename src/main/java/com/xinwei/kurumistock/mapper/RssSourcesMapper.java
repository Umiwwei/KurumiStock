package com.xinwei.kurumistock.mapper;


import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.xinwei.kurumistock.model.RssSources;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

import java.util.List;

@Mapper
public interface RssSourcesMapper extends BaseMapper<RssSources> {
    /**
     * 查询所有活跃的RSS源
     *
     * @return 活跃的RSS源列表
     */
    @Select("SELECT * FROM rss_sources WHERE is_active = true")
    List<RssSources> selectActiveSources();

    /**
     * 更新源的最后获取时间和错误计数
     *
     * @param source RSS源
     * @return 更新记录数
     */
    @Update("UPDATE rss_sources " +
            "SET last_fetch_time = #{lastFetchTime}, " +
            "error_count = #{errorCount} " +
            "WHERE source_id = #{sourceId}")
    int updateSourceFetchStatus(RssSources source);
}
