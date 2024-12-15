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

    // 创建新的 ProjectTodo
    public void createProjectTodo(ProjectTodo projectTodo) {

        projectTodoMapper.insertProjectTodo(projectTodo);
    }

    // 根据 ID 获取 ProjectTodo
    public ProjectTodo getProjectTodoById(Long id) {
        // 使用 Optional 包装返回值，避免返回 null
        return projectTodoMapper.getProjectTodoById(id);
    }

    // 更新 ProjectTodo
    public void updateProjectTodo(ProjectTodo projectTodo) {
        if(projectTodo.getId()==null){
            projectTodoMapper.insertProjectTodo(projectTodo);
        }else {
            projectTodoMapper.updateProjectTodo(projectTodo);
        }
    }

    // 删除 ProjectTodo
    public void deleteProjectTodo(Long id) {
        // 可以添加删除前的逻辑或验证
        projectTodoMapper.deleteProjectTodo(id);
    }

    // 获取所有 ProjectTodo
    public List<ProjectTodo> getAllProjectTodos() {
        return projectTodoMapper.getAllProjectTodos();
    }

    // 获取待办事项列表，可以加一些业务逻辑，比如分页或过滤
    public List<ProjectTodo> getPendingTodos() {
        return projectTodoMapper.getAllProjectTodos().stream()
                .filter(todo -> "waiting".equals(todo.getStatus())) // 只返回状态为 "waiting" 的待办事项
                .toList();
    }
}
