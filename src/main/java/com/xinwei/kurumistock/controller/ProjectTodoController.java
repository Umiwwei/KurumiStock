package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.ProjectTodo;
import com.xinwei.kurumistock.service.ProjectTodoService;
import org.apache.tomcat.util.http.fileupload.ByteArrayOutputStream;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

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
    @PutMapping("/update")
    public void updateProjectTodo(@RequestBody ProjectTodo projectTodo) {
        projectTodoService.updateProjectTodo(projectTodo);
    }

    // 删除 ProjectTodo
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

    //下载
    @GetMapping("/download")
    public ResponseEntity<byte[]> downloadTodoList() throws IOException {
        // 获取所有项目待办事项
        List<ProjectTodo> projectList = projectTodoService.getAllProjectTodos();

        // 创建一个 CSV 内容字符串
        StringBuilder csvContent = new StringBuilder();
        csvContent.append("ID,Title,Content,Type,Limit Time,Begin Time,End Time,Status,Creator,Create Time\n");

        for (ProjectTodo project : projectList) {
            csvContent.append(project.getId())
                    .append(",").append(project.getTitle())
                    .append(",").append(project.getContent())
                    .append(",").append(project.getType())
                    .append(",").append(project.getLimitTime())
                    .append(",").append(project.getBeginTime())
                    .append(",").append(project.getEndTime())
                    .append(",").append(project.getStatus())
                    .append(",").append(project.getCreator())
                    .append(",").append(project.getCreateTime())
                    .append("\n");
        }

        // 使用 ZipOutputStream 将 CSV 数据压缩成 ZIP 文件
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try (ZipOutputStream zipOut = new ZipOutputStream(byteArrayOutputStream)) {
            ZipEntry zipEntry = new ZipEntry("todo_list.csv");
            zipOut.putNextEntry(zipEntry);
            // 使用 OutputStreamWriter 来指定 UTF-8 编码
            Writer writer = new OutputStreamWriter(zipOut, "GBK");
            writer.write(csvContent.toString());
            writer.flush();
            zipOut.closeEntry();
        }

        byte[] zipBytes = byteArrayOutputStream.toByteArray();

        // 设置响应头，指定下载文件的名称
        HttpHeaders headers = new HttpHeaders();
        headers.add(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=todo_list.zip");
        headers.add(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_OCTET_STREAM_VALUE);

        // 返回 ZIP 文件作为响应体
        return ResponseEntity.ok()
                .headers(headers)
                .body(zipBytes);
    }
}
