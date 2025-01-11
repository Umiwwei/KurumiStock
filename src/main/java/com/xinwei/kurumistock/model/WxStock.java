package com.xinwei.kurumistock.model;


import lombok.Getter;
import lombok.Setter;

@Getter
@Setter
public class WxStock {
    String stock_number ;
    String get_time;
    double new_price;
    double buy_vol ;
    double sell_vol ;
    double turnover_rate;
}