package com.xinwei.kurumistock.model;

import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;

@Data
@NoArgsConstructor
@AllArgsConstructor
public class SentimentResult {
    private String text;
    private String sentiment;
    private double score;
    private List<SentimentDetail> details;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    public static class SentimentDetail {
        private String label;
        private double score;
    }
}
