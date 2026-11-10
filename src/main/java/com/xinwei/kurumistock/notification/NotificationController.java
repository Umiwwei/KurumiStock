package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.util.List;

/**
 * 站内通知接口（ADR 0021、ADR 0023）。用户只从 JWT 取，路径里没有 userId；标记已读只能标记自己的通知，
 * 别人的通知和不存在的通知一样返回 404，不暴露是否存在。
 */
@RestController
@RequestMapping("/api/notifications")
public class NotificationController {

    private static final int DEFAULT_LIMIT = 20;
    private static final int MAX_LIMIT = 100;

    private final NotificationService notificationService;
    private final NotificationStreamService streamService;

    public NotificationController(NotificationService notificationService,
                                  NotificationStreamService streamService) {
        this.notificationService = notificationService;
        this.streamService = streamService;
    }

    /**
     * 本人通知，按 notificationId 倒序、limit 默认 20、最多 100。
     * {@code before} 传上一页最后一条的 notificationId 做游标；{@code unread=true} 只看未读。
     */
    @GetMapping
    public List<NotificationDto> list(@RequestParam(defaultValue = "20") int limit,
                                      @RequestParam(required = false) Long before,
                                      @RequestParam(defaultValue = "false") boolean unread) {
        return notificationService.list(CurrentUser.id(), Math.clamp(limit, 1, MAX_LIMIT), before, unread);
    }

    @GetMapping("/unread-count")
    public UnreadCount unreadCount() {
        return new UnreadCount(notificationService.unreadCount(CurrentUser.id()));
    }

    /**
     * 实时通知流（ADR 0023，SSE 长连接）。用户从 JWT 取，不接受路径或查询参数里的 userId：
     * 谁连上就只推谁的通知。前端用 fetch 带 Authorization 头订阅（EventSource 不能带自定义头），
     * 断线后指数退避重连；连不上或功能关闭时前端退回 60 秒轮询。
     * <p>
     * 帧：{@code id:<eventId>} + {@code event:notification} + {@code data:<NotificationDto JSON>}，
     * 建连先发注释行 {@code : connected}，之后每 20 秒发 {@code : ping} 保活。
     * <p>
     * 推送只在通知落库提交之后发生，所以这里不会出现「读到还没提交的通知」。
     * 鉴权只在建连时做一次，所以连接最多活到令牌过期为止（和配置的超时取小）：到点服务端关掉，
     * 前端重连时用的是当时的令牌，过期了就是 401。
     * {@code app.notification.stream.enabled=false} 时返回 503（明确失败，不是一条空流）；
     * 同一个用户已挂满 {@code app.notification.stream.max-connections-per-user} 条连接时返回 429。
     */
    @Operation(operationId = "streamNotifications",
            summary = "订阅本站内通知的实时推送（SSE 长连接，只能收到 JWT 里那个用户的通知）")
    @ApiResponses({
            // 显式写 content：不写的话 springdoc 会把 SseEmitter 这个内部类当成每个状态码的响应体，
            // 错误响应也被标成 text/event-stream，生成的客户端会按 SSE 去解析错误
            @ApiResponse(responseCode = "200", description = "text/event-stream：连上就一直开着，直到客户端断开或超时",
                    content = @Content(mediaType = MediaType.TEXT_EVENT_STREAM_VALUE,
                            schema = @Schema(type = "string"))),
            @ApiResponse(responseCode = "401", description = "没有有效的 JWT", content = @Content),
            @ApiResponse(responseCode = "429", description = "这个用户的实时推送连接数已达上限", content = @Content),
            @ApiResponse(responseCode = "503", description = "实时推送已关闭（app.notification.stream.enabled=false）",
                    content = @Content)})
    @GetMapping(path = "/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public SseEmitter stream() {
        return streamService.subscribe(CurrentUser.id(), CurrentUser.tokenExpiresAtOrNull());
    }

    /** 标记已读；不是本人的通知返回 404。 */
    @ApiResponses({
            @ApiResponse(responseCode = "200", description = "已标记为已读（重复标记也成功）"),
            @ApiResponse(responseCode = "404", description = "通知不存在或不属于当前用户")})
    @PutMapping("/{notificationId}/read")
    public ResponseEntity<Void> markRead(@PathVariable long notificationId) {
        if (!notificationService.markRead(notificationId, CurrentUser.id())) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "通知不存在");
        }
        return ResponseEntity.ok().build();
    }

    /** 把本人所有未读通知标记为已读，返回本次标记条数。 */
    @PostMapping("/read-all")
    public ReadAllResult markAllRead() {
        return new ReadAllResult(notificationService.markAllRead(CurrentUser.id()));
    }

    public record UnreadCount(long count) {
    }

    public record ReadAllResult(int count) {
    }
}
