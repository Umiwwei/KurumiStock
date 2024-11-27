package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class Stock {
    String stock_number ;
    String get_time;
    double open_price;
    double close_price;
    double highest_price;
    double lowest_price;
    int turnover;
    double turnover_price;
    double amplitude;
    double price_amplitude;
    double price_change;
    double turnover_rate;
}
