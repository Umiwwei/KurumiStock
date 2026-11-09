package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.security.CurrentUser;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import io.swagger.v3.oas.annotations.responses.ApiResponses;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;

/**
 * 站内通知接口（ADR 0021）。用户只从 JWT 取，路径里没有 userId；标记已读只能标记自己的通知，
 * 别人的通知和不存在的通知一样返回 404，不暴露是否存在。
 */
@RestController
@RequestMapping("/api/notifications")
public class NotificationController {

    private static final int DEFAULT_LIMIT = 20;
    private static final int MAX_LIMIT = 100;

    private final NotificationService notificationService;

    public NotificationController(NotificationService notificationService) {
        this.notificationService = notificationService;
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
