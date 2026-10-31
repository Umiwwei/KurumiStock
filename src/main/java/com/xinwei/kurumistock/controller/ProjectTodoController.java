package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ProjectTodo;
import com.xinwei.kurumistock.service.ProjectTodoService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@CrossOrigin(origins = "http://localhost:5173") // 允许指定来源的跨域请求
@RequestMapping("/projectTodo") // 设置基础路径
public class ProjectTodoController {

    private final ProjectTodoService projectTodoService;

    // 构造器注入 ProjectTodoService
    @Autowired
    public ProjectTodoController(ProjectTodoService projectTodoService) {
        this.projectTodoService = projectTodoService;
    }

    // 创建新的 ProjectTodo
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping("/create")
    public void createProjectTodo(@RequestBody ProjectTodo projectTodo) {
        projectTodoService.createProjectTodo(projectTodo);
    }

    // 根据 ID 获取 ProjectTodo
    @GetMapping("/{id}")
    public ProjectTodo getProjectTodoById(@PathVariable Long id) {
        return projectTodoService.getProjectTodoById(id);
    }

    // 更新 ProjectTodo
    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/update")
    public void updateProjectTodo(@RequestBody ProjectTodo projectTodo) {
        projectTodoService.updateProjectTodo(projectTodo);
    }

    // 删除 ProjectTodo
    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/delete/{id}")
    public void deleteProjectTodo(@PathVariable Long id) {
        projectTodoService.deleteProjectTodo(id);
    }

    // 获取所有 ProjectTodo
    @GetMapping("/query")
    public List<ProjectTodo> getAllProjectTodos() {
        System.out.println("查询内容："+projectTodoService.getAllProjectTodos());
        return projectTodoService.getAllProjectTodos();
    }

    // 获取状态为 "waiting" 的所有待办事项
    @GetMapping("/pending")
    public List<ProjectTodo> getPendingTodos() {
        return projectTodoService.getPendingTodos();
    }
}
