package com.xinwei.kurumistock.model;


import lombok.Getter;
import lombok.Setter;

@Getter
@Setter
public class WxStock {
    String stockNumber;
    String getTime;
    double newPrice;
    double buyVol;
    double sellVol;
    double turnoverRate;
}