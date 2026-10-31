package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ProjectTodoMapper;
import com.xinwei.kurumistock.model.ProjectTodo;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Optional;

@Service
public class ProjectTodoService {

    @Autowired
    private ProjectTodoMapper projectTodoMapper;

    // 创建待办，所有者是 ownerId（由控制器按登录用户传入），请求体里的 user_id 被覆盖
    public void createProjectTodo(ProjectTodo projectTodo, int ownerId) {
        projectTodo.setId(null);
        projectTodo.setUser_id((long) ownerId);
        projectTodoMapper.insertProjectTodo(projectTodo);
    }

    // 根据 ID 获取待办，归属由控制器校验
    public ProjectTodo getProjectTodoById(Long id) {
        return projectTodoMapper.getProjectTodoById(id);
    }

    // 更新待办。调用方要先校验归属并把 user_id 设成记录原来的所有者；SQL 也带上所有者条件
    public void updateProjectTodo(ProjectTodo projectTodo) {
        projectTodoMapper.updateProjectTodo(projectTodo);
    }

    // 删除待办（已经校验过归属的记录）
    public void deleteProjectTodo(ProjectTodo projectTodo) {
        projectTodoMapper.deleteProjectTodo(projectTodo.getId(), projectTodo.getUser_id());
    }

    // 当前用户能看到的待办：自己的；管理员另外加上没有所有者的历史待办
    public List<ProjectTodo> getVisibleTodos(int userId, boolean admin) {
        return projectTodoMapper.findVisibleTodos(userId, admin);
    }

    // 当前用户能看到的、状态为 "waiting" 的待办
    public List<ProjectTodo> getPendingTodos(int userId, boolean admin) {
        return getVisibleTodos(userId, admin).stream()
                .filter(todo -> "waiting".equals(todo.getStatus()))
                .toList();
    }
}
