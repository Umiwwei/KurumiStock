package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Feedback;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.FeedbackService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.web.bind.annotation.*;

import java.time.LocalDateTime;
import java.util.List;

@RestController
@RequestMapping("/api/feedback")
@CrossOrigin(origins = "http://localhost:5173")
public class FeedbackController {

    @Autowired
    private FeedbackService feedbackService;

    // 获取所有反馈（管理员）
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/")
    public List<Feedback> getAllFeedback() {
        return feedbackService.getAllFeedback();
    }

    // 根据用户 ID 获取反馈
    @GetMapping("/user/{userId}")
    public List<Feedback> getFeedbackByUserId(@PathVariable int userId) {
        return feedbackService.getFeedbackByUserId(userId);
    }

    // 添加反馈
    @PostMapping("/")
    public ResponseEntity<String> addFeedback(@RequestBody Feedback feedback) {
        feedback.setCreateTime(LocalDateTime.now());
        int result = feedbackService.addFeedback(feedback);
        if (result > 0) {
            return ResponseEntity.ok("Feedback added successfully.");
        } else {
            return ResponseEntity.status(500).body("Failed to add feedback.");
        }
    }

    // 更新反馈
    @PutMapping("/{feedbackId}")
    public ResponseEntity<String> updateFeedback(@PathVariable int feedbackId, @RequestBody Feedback feedback) {
        Feedback existing = CurrentUser.requireOwned(feedbackService.getFeedback(feedbackId), Feedback::getUserId);
        feedback.setFeedbackId(feedbackId);
        feedback.setUserId(existing.getUserId());
        int result = feedbackService.updateFeedback(feedback);
        if (result > 0) {
            return ResponseEntity.ok("Feedback updated successfully.");
        } else {
            return ResponseEntity.status(500).body("Failed to update feedback.");
        }
    }

    // 删除反馈
    @DeleteMapping("/{feedbackId}")
    public ResponseEntity<String> deleteFeedback(@PathVariable int feedbackId) {
        Feedback existing = CurrentUser.requireOwned(feedbackService.getFeedback(feedbackId), Feedback::getUserId);
        int result = feedbackService.deleteFeedback(feedbackId, existing.getUserId());
        if (result > 0) {
            return ResponseEntity.ok("Feedback deleted successfully.");
        } else {
            return ResponseEntity.status(500).body("Failed to delete feedback.");
        }
    }

    // 导出反馈（管理员）
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/export")
    public ResponseEntity<String> exportFeedback() {
        String result = feedbackService.exportFeedbackToFile();
        if (result.contains("success")) {
            return ResponseEntity.ok(result);
        } else {
            return ResponseEntity.status(500).body(result);
        }
    }

    // 打印统计信息（管理员）
    @PreAuthorize("hasRole('ADMIN')")
    @GetMapping("/stats")
    public ResponseEntity<String> printFeedbackStats() {
        String stats = feedbackService.printFeedbackStats();
        return ResponseEntity.ok(stats);
    }
}

