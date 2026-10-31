package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserPosition;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.UserPositionService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.util.List;

@RestController
@CrossOrigin(origins = "http://localhost:5173")
@RequestMapping("/api/user_positions")
public class UserPositionController {

    @Autowired
    private UserPositionService userPositionService;

    @GetMapping("/user/{userId}")
    public List<UserPosition> getPositionsByUserId(@PathVariable int userId) {
        List<UserPosition> userPositions = userPositionService.getPositionsByUserId(userId);
        return userPositions;
    }

    // 持仓只由交易结算修改（买入、卖出、挂单成交），普通用户直接增删改持仓等于凭空造股票再卖出换钱。
    // 下面三个接口只留给管理员修正数据
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping
    public int addPosition(@RequestBody UserPosition userPosition) {
        return userPositionService.addPosition(userPosition);
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/{positionId}")
    public int updatePosition(@PathVariable int positionId, @RequestBody UserPosition userPosition) {
        UserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), UserPosition::getUserId);
        userPosition.setPositionId(positionId);
        userPosition.setUserId(existing.getUserId());
        return userPositionService.updatePosition(userPosition);
    }

    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/{positionId}")
    public int deletePosition(@PathVariable int positionId) {
        UserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), UserPosition::getUserId);
        return userPositionService.deletePosition(positionId, existing.getUserId());
    }

    // 导出持仓为 TXT 下载，不在服务器上落文件
    @GetMapping(value = "/export/{userId}", produces = MediaType.TEXT_PLAIN_VALUE)
    public ResponseEntity<byte[]> exportPositionsToFile(@PathVariable int userId) {
        // OwnershipInterceptor 已经按路径校验过 userId，这里再拦一次，不只依赖路径规则
        if (!CurrentUser.isAdmin() && CurrentUser.id() != userId) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "不能导出其他用户的持仓");
        }
        StringBuilder content = new StringBuilder("Position ID | Symbol | Quantity | Entry Price | Entry Time | Status\n");
        for (UserPosition position : userPositionService.getPositionsByUserId(userId)) {
            content.append(position.getPositionId()).append(" | ").append(position.getSymbol()).append(" | ")
                    .append(position.getQuantity()).append(" | ").append(position.getEntryPrice()).append(" | ")
                    .append(position.getEntryTime()).append(" | ").append(position.getStatus()).append('\n');
        }
        return ResponseEntity.ok()
                .contentType(new MediaType(MediaType.TEXT_PLAIN, StandardCharsets.UTF_8))
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment()
                        .filename("user_positions_" + userId + ".txt").build().toString())
                .body(content.toString().getBytes(StandardCharsets.UTF_8));
    }
}
