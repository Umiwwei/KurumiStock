package com.xinwei.kurumistock.marketdata.stream;

import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.util.List;

@RestController
public class QuoteStreamController {
    private final QuoteStreamService stream;
    public QuoteStreamController(QuoteStreamService stream) { this.stream = stream; }

    @Operation(operationId = "streamQuotes", summary = "订阅指定股票的最新报价；重连恢复当前快照，不回补逐笔")
    @ApiResponse(responseCode = "200", description = "SSE event:quotes；data 是 QuoteUpdate 数组，包含 symbol/ts/seq/price/size",
            content = @Content(mediaType = MediaType.TEXT_EVENT_STREAM_VALUE, schema = @Schema(type = "string")))
    @ApiResponse(responseCode = "400", description = "须指定 1～50 个合法代码", content = @Content)
    @ApiResponse(responseCode = "401", description = "没有有效的用户 JWT", content = @Content)
    @ApiResponse(responseCode = "429", description = "连接数达到上限", content = @Content)
    @ApiResponse(responseCode = "503", description = "初始报价快照暂不可用", content = @Content)
    @GetMapping(path = "/api/market/quotes/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public SseEmitter stream(@RequestParam List<String> symbols) {
        return stream.subscribe(CurrentUser.id(), CurrentUser.tokenExpiresAtOrNull(), symbols);
    }
}
