package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.WxUserPosition;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.WxUserPositionService;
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
@RequestMapping("/wxstock/user_positions")
public class WxUserPositionController {

    @Autowired
    private WxUserPositionService userPositionService;

    @GetMapping("/user/{userId}")
    public List<WxUserPosition> getPositionsByUserId(@PathVariable int userId) {
        List<WxUserPosition> userPositions = userPositionService.getPositionsByUserId(userId);
        return userPositions;
    }

    // 持仓只由交易结算修改（买入、卖出、挂单成交），普通用户直接增删改持仓等于凭空造股票再卖出换钱。
    // 下面三个接口只留给管理员修正数据
    @PreAuthorize("hasRole('ADMIN')")
    @PostMapping
    public int addPosition(@RequestBody WxUserPosition userPosition) {
        return userPositionService.addPosition(userPosition);
    }

    @PreAuthorize("hasRole('ADMIN')")
    @PutMapping("/{positionId}")
    public int updatePosition(@PathVariable int positionId, @RequestBody WxUserPosition userPosition) {
        WxUserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), WxUserPosition::getUserId);
        userPosition.setPositionId(positionId);
        userPosition.setUserId(existing.getUserId());
        return userPositionService.updatePosition(userPosition);
    }

    @PreAuthorize("hasRole('ADMIN')")
    @DeleteMapping("/{positionId}")
    public int deletePosition(@PathVariable int positionId) {
        WxUserPosition existing = CurrentUser.requireOwned(userPositionService.getPositionById(positionId), WxUserPosition::getUserId);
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
        for (WxUserPosition position : userPositionService.getPositionsByUserId(userId)) {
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
