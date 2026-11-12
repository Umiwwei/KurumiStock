package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.memory.MemoryModels.MemorySnapshot;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryWriteRequest;
import com.xinwei.kurumistock.memory.MemoryModels.MemoryWriteResult;
import com.xinwei.kurumistock.memory.MemoryService;
import com.xinwei.kurumistock.memory.MemoryService.MemoryWriteRejected;
import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.extensions.Extension;
import io.swagger.v3.oas.annotations.extensions.ExtensionProperty;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Pattern;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * Agent 读写当前用户的长期记忆（P3 D1/D2）。这两个接口<b>不是模型工具</b>：契约里标了 {@code x-agent-tool: false}，
 * Agent 生成类型时把它们放进单独的服务接口表，模型在对话里调不到，MCP 也不会暴露（p3-memory-plan §2）。
 */
@RestController
@RequestMapping(path = AgentApi.PREFIX + "/memories", produces = MediaType.APPLICATION_JSON_VALUE)
@Tag(name = "Agent：记忆", description = "Agent 服务自己调用，不是模型工具")
@AgentContentSource("memory")
public class AgentMemoryController {

    public static final String IDEMPOTENCY_KEY_HEADER = "Idempotency-Key";

    private final MemoryService memory;

    public AgentMemoryController(MemoryService memory) {
        this.memory = memory;
    }

    @GetMapping
    @Operation(operationId = "get_memories",
            summary = "读取当前用户的开关状态和全部记忆（每轮开始前注入、每轮结束后交给抽取器）",
            description = "关闭记忆时 items 为空；没看过记忆说明（noticeAcknowledged=false）时不要抽取。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = "false")))
    public MemorySnapshot snapshot() {
        return memory.snapshot(CurrentUser.id());
    }

    @PostMapping(consumes = MediaType.APPLICATION_JSON_VALUE)
    @Operation(operationId = "write_memories",
            summary = "写入一轮的抽取结果（已经过 Agent 侧的保存前过滤）",
            description = "必须带 Idempotency-Key：同一个键重放同样的请求体时不再执行，返回第一次涉及的 ID（written 取当前内容），配不同请求体返回 409"
                    + " idempotency_key_reused。用户关闭记忆或还没看过说明时返回 409 memory_disabled。"
                    + "不存在或不属于本人的 ID 不报错，列在 ignored 里。",
            extensions = @Extension(properties = @ExtensionProperty(name = AgentApi.TOOL_EXTENSION, value = "false")))
    public MemoryWriteResult write(
            @Parameter(description = "幂等键，1–64 位字母、数字、- 或 _；建议每轮生成一个 UUID")
            @RequestHeader(IDEMPOTENCY_KEY_HEADER) @Pattern(regexp = "^[A-Za-z0-9_-]{1,64}$") String idempotencyKey,
            @Valid @RequestBody MemoryWriteRequest request) {
        try {
            return memory.write(CurrentUser.id(), idempotencyKey, request);
        } catch (MemoryWriteRejected e) {
            AgentError error = switch (e.reason()) {
                case MEMORY_DISABLED -> AgentError.MEMORY_DISABLED;
                case IDEMPOTENCY_KEY_REUSED -> AgentError.IDEMPOTENCY_KEY_REUSED;
                case EMPTY_CONTENT, INVALID_UPSERT -> AgentError.INVALID_ARGUMENT;
            };
            throw new AgentApiException(error, e.getMessage());
        }
    }
}
