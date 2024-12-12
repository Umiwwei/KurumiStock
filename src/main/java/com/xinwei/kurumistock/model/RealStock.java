package com.xinwei.kurumistock.model;

import lombok.Data;

@Data
public class RealStock {
    String stock_number;
    String get_time;
    double new_price;
    int buy_vol;
    int sell_vol;
    double turnover_rate;
}
