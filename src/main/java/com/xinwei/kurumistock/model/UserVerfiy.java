package com.xinwei.kurumistock.model;

import lombok.Builder;

@Builder
public class UserVerfiy {
    private String name;
    private String surname;
    private String email;
    private String password;
    private String api_token;
}
