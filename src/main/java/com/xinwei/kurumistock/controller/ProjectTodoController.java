package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ProjectTodo;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.ProjectTodoService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;

/**
 * 待办：每人各自一份。所有者由服务端按登录用户决定，请求体里的 user_id 一律忽略。
 * <p>
 * 改成按人归属之前写入的待办由 V6 迁移归给 ID 最小的管理员。迁移时没有管理员的话它们保持没有所有者
 * （user_id 为空），这里兜底：只有管理员能看到和修改，见 security.md。
 */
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

    // 创建自己的待办
    @PostMapping("/create")
    public void createProjectTodo(@RequestBody ProjectTodo projectTodo) {
        projectTodoService.createProjectTodo(projectTodo, CurrentUser.id());
    }

    // 根据 ID 获取待办：不存在、不是自己的都返回 404
    @GetMapping("/{id}")
    public ProjectTodo getProjectTodoById(@PathVariable Long id) {
        return owned(id);
    }

    // 更新自己的待办；不带 id 时新建（前端新增也走这个接口）
    @PutMapping("/update")
    public void updateProjectTodo(@RequestBody ProjectTodo projectTodo) {
        if (projectTodo.getId() == null) {
            projectTodoService.createProjectTodo(projectTodo, CurrentUser.id());
            return;
        }
        ProjectTodo existing = owned(projectTodo.getId());
        // 不信任请求体里的 user_id：所有者以数据库里的为准，防止把待办转给别人
        projectTodo.setUser_id(existing.getUser_id());
        projectTodoService.updateProjectTodo(projectTodo);
    }

    // 删除自己的待办
    @DeleteMapping("/delete/{id}")
    public void deleteProjectTodo(@PathVariable Long id) {
        projectTodoService.deleteProjectTodo(owned(id));
    }

    // 自己的全部待办；管理员另外能看到没有所有者的历史待办
    @GetMapping("/query")
    public List<ProjectTodo> getAllProjectTodos() {
        return projectTodoService.getVisibleTodos(CurrentUser.id(), CurrentUser.isAdmin());
    }

    // 自己的状态为 "waiting" 的待办
    @GetMapping("/pending")
    public List<ProjectTodo> getPendingTodos() {
        return projectTodoService.getPendingTodos(CurrentUser.id(), CurrentUser.isAdmin());
    }

    /**
     * 按 ID 取当前用户能操作的待办，否则 404（不区分「不存在」和「不是你的」）。
     * 管理员能操作所有待办，包括没有所有者的历史待办；普通用户只能操作自己的。
     */
    private ProjectTodo owned(Long id) {
        ProjectTodo todo = projectTodoService.getProjectTodoById(id);
        if (todo != null && todo.getUser_id() == null && CurrentUser.isAdmin()) {
            return todo;
        }
        if (todo == null || todo.getUser_id() == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "记录不存在");
        }
        return CurrentUser.requireOwned(todo, t -> Math.toIntExact(t.getUser_id()));
    }
}
