package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.Feedback;
import com.xinwei.kurumistock.mapper.FeedbackMapper;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.io.BufferedWriter;
import java.io.FileWriter;
import java.io.IOException;
import java.time.format.DateTimeFormatter;
import java.util.List;

@Service
public class FeedbackService {

    @Autowired
    private FeedbackMapper feedbackMapper;

    // 获取所有反馈
    public List<Feedback> getAllFeedback() {
        return feedbackMapper.findAll();
    }

    // 根据用户 ID 获取反馈
    public List<Feedback> getFeedbackByUserId(int userId) {
        return feedbackMapper.findByUserId(userId);
    }

    // 添加反馈
    public int addFeedback(Feedback feedback) {
        return feedbackMapper.save(feedback);
    }

    // 更新反馈
    public int updateFeedback(Feedback feedback) {
        return feedbackMapper.update(feedback);
    }

    // 删除反馈
    public Feedback getFeedback(int feedbackId) {
        return feedbackMapper.findById(feedbackId);
    }

    public int deleteFeedback(int feedbackId, int ownerId) {
        return feedbackMapper.delete(feedbackId, ownerId);
    }

    // 导出反馈数据
    public String exportFeedbackToFile() {
        List<Feedback> feedbacks = feedbackMapper.findAll();
        String filePath = "D:/feedback_export.txt";

        try (BufferedWriter writer = new BufferedWriter(new FileWriter(filePath))) {
            writer.write("Feedback ID | User ID | Type | Content | Create Time");
            writer.newLine();
            for (Feedback feedback : feedbacks) {
                writer.write(feedback.getFeedbackId() + " | " + feedback.getUserId() + " | "
                        + feedback.getType() + " | " + feedback.getContent() + " | "
                        + feedback.getCreateTime().format(DateTimeFormatter.ISO_LOCAL_DATE_TIME));
                writer.newLine();
            }
        } catch (IOException e) {
            return "Failed to export feedback.";
        }
        return "Feedback exported successfully to: " + filePath;
    }

    // 打印统计信息
    public String printFeedbackStats() {
        List<Feedback> feedbacks = feedbackMapper.findAll();
        int totalFeedbacks = feedbacks.size();
        long surveyCount = feedbacks.stream().filter(f -> "survey".equals(f.getType())).count();
        long complaintCount = feedbacks.stream().filter(f -> "complaint".equals(f.getType())).count();

        return "Total Feedbacks: " + totalFeedbacks + ", Surveys: " + surveyCount + ", Complaints: " + complaintCount;
    }
}

