package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ProjectTodo;
import org.apache.ibatis.annotations.*;

import java.util.List;

@Mapper
public interface ProjectTodoMapper {

    // 插入新记录
    @Insert("INSERT INTO project_todo (parent_id, object_id, title, content, type, limit_time, " +
            "end_tag, begin_time, end_time, status, creator, creator_id, create_time) " +
            "VALUES (#{parentId}, #{objectId}, #{title}, #{content}, #{type}, #{limitTime}, " +
            "#{endTag}, #{beginTime}, #{endTime}, #{status}, #{creator}, #{creatorId}, #{createTime})")
    @Options(useGeneratedKeys = true, keyProperty = "id")
    void insertProjectTodo(ProjectTodo projectTodo);

    // 根据 ID 查询
    @Select("SELECT * FROM project_todo WHERE id = #{id}")
    ProjectTodo getProjectTodoById(Long id);

    // 更新记录
    @Update("UPDATE project_todo SET parent_id = #{parentId}, object_id = #{objectId}, title = #{title}, " +
            "content = #{content}, type = #{type}, limit_time = #{limitTime}, end_tag = #{endTag}, " +
            "begin_time = #{beginTime}, end_time = #{endTime}, status = #{status}, creator = #{creator}, " +
            "creator_id = #{creatorId}, create_time = #{createTime} WHERE id = #{id}")
    void updateProjectTodo(ProjectTodo projectTodo);

    // 删除记录
    @Delete("DELETE FROM project_todo WHERE id = #{id}")
    void deleteProjectTodo(Long id);

    // 查询所有记录
    @Select("SELECT * FROM project_todo")
    List<ProjectTodo> getAllProjectTodos();
}
