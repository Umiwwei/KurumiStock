package com.xinwei.kurumistock.memory;

import com.xinwei.kurumistock.memory.MemoryModels.MemoryList;
import com.xinwei.kurumistock.memory.MemoryModels.MemorySettings;
import com.xinwei.kurumistock.memory.MemoryModels.MemorySettingsUpdate;
import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.format.annotation.DateTimeFormat;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.time.LocalDateTime;

/**
 * 前端的记忆管理（P3 D3/D4）：只能看和改自己的记忆，管理员也一样（不做管理员查看他人记忆）。
 * 用户只从 JWT 取；按 ID 删除别人的记忆和删除不存在的记忆一样返回 404。
 */
@RestController
@RequestMapping(path = "/api/v1/memories", produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "记忆", description = "助手记住的当前用户的偏好和事实")
public class MemoryController {

    private final MemoryService memory;

    public MemoryController(MemoryService memory) {
        this.memory = memory;
    }

    @GetMapping
    @Operation(operationId = "listMemories", summary = "我的全部记忆：画像在前，其余按更新时间倒序",
            description = "给了 updatedSince 时只返回在它之后（含）新增或修改的，回答下方的「已记住」提示用它拉取本轮记下的内容。"
                    + "updatedSince 要用上一次响应里的 serverTime 推算，不要用浏览器时钟")
    public MemoryList list(
            @Parameter(description = "只返回这个时间之后（含）新增或修改的，例如 2026-11-03T14:30:00")
            @RequestParam(required = false) @DateTimeFormat(iso = DateTimeFormat.ISO.DATE_TIME) LocalDateTime updatedSince) {
        return memory.list(CurrentUser.id(), updatedSince);
    }

    @DeleteMapping("/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Operation(operationId = "deleteMemory", summary = "删除我的一条记忆（硬删除）；不存在或不是自己的返回 404")
    public void delete(@PathVariable long id) {
        if (!memory.delete(CurrentUser.id(), id)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "记录不存在");
        }
    }

    @DeleteMapping
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Operation(operationId = "deleteAllMemories", summary = "清空我的全部记忆（硬删除），不改变开关")
    public void deleteAll() {
        memory.deleteAll(CurrentUser.id());
    }

    @GetMapping("/settings")
    @Operation(operationId = "getMemorySettings", summary = "我的记忆设置：是否开启、是否看过记忆说明")
    public MemorySettings settings() {
        return memory.settings(CurrentUser.id());
    }

    @PutMapping(path = "/settings", consumes = MediaType.APPLICATION_JSON_VALUE)
    @Operation(operationId = "updateMemorySettings", summary = "开启或关闭记忆；关闭时可以同时删除全部记忆（deleteAll=true）")
    public MemorySettings updateSettings(@Valid @RequestBody MemorySettingsUpdate update) {
        boolean deleteAll = Boolean.TRUE.equals(update.deleteAll());
        if (update.enabled() && deleteAll) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "deleteAll 只能在关闭记忆时使用");
        }
        return memory.updateSettings(CurrentUser.id(), update.enabled(), deleteAll);
    }

    @PostMapping("/notice")
    @Operation(operationId = "acknowledgeMemoryNotice", summary = "记录我已经看过记忆说明；之后助手才会开始记（D4：先告知、后保存）。重复调用保留第一次的时间")
    public MemorySettings acknowledgeNotice() {
        return memory.acknowledgeNotice(CurrentUser.id());
    }
}
