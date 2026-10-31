package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ProjectTodo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface ProjectTodoMapper {

    // 插入新记录
    @Insert("INSERT INTO project_todo (user_id, parent_id, object_id, title, content, type, limit_time, " +
            "end_tag, begin_time, end_time, status, creator, creator_id, create_time) " +
            "VALUES (#{user_id}, #{parent_Id}, #{object_Id}, #{title}, #{content}, #{type}, #{limit_Time}, " +
            "#{end_Tag}, #{begin_Time}, #{end_Time}, #{status}, #{creator}, #{creator_Id}, NOW())")
    @Options(useGeneratedKeys = true, keyProperty = "id")
    void insertProjectTodo(ProjectTodo projectTodo);

    // 根据 ID 查询。ProjectTodo 的字段名形如 parent_Id，不能自动映射，所以显式声明
    @Select("SELECT * FROM project_todo WHERE id = #{id}")
    @Results(id = "projectTodo", value = {
            @Result(column = "id", property = "id", id = true),
            @Result(column = "user_id", property = "user_id"),
            @Result(column = "parent_id", property = "parent_Id"),
            @Result(column = "object_id", property = "object_Id"),
            @Result(column = "limit_time", property = "limit_Time"),
            @Result(column = "end_tag", property = "end_Tag"),
            @Result(column = "begin_time", property = "begin_Time"),
            @Result(column = "end_time", property = "end_Time"),
            @Result(column = "creator_id", property = "creator_Id"),
            @Result(column = "create_time", property = "create_Time")
    })
    ProjectTodo getProjectTodoById(Long id);

    // 更新记录
    @Update("UPDATE project_todo SET parent_id = #{parent_Id}, object_id = #{object_Id}, title = #{title}, " +
            "content = #{content}, type = #{type}, limit_time = #{limit_Time}, end_tag = #{end_Tag}, " +
            "begin_time = #{begin_Time}, end_time = #{end_Time}, status = #{status}, creator = #{creator}, " +
            "creator_id = #{creator_Id}, create_time = NOW() WHERE id = #{id} AND user_id IS NOT DISTINCT FROM #{user_id}")
    void updateProjectTodo(ProjectTodo projectTodo);

    // 删除记录
    // user_id 为空的是历史待办（只有管理员能删），所以用 IS NOT DISTINCT FROM 比较
    @Delete("DELETE FROM project_todo WHERE id = #{id} AND user_id IS NOT DISTINCT FROM #{userId}")
    void deleteProjectTodo(@Param("id") Long id, @Param("userId") Long userId);

    // 本人的待办；管理员另外加上没有所有者的历史待办
    @Select("SELECT * FROM project_todo WHERE user_id = #{userId} OR (#{admin} AND user_id IS NULL) ORDER BY id")
    @ResultMap("projectTodo")
    List<ProjectTodo> findVisibleTodos(@Param("userId") int userId, @Param("admin") boolean admin);
}
