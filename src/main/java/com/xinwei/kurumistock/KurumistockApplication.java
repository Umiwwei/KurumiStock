package com.xinwei.kurumistock;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.servlet.support.SpringBootServletInitializer;

@SpringBootApplication
public class KurumistockApplication extends SpringBootServletInitializer {

	public static void main(String[] args) {
		SpringApplication.run(KurumistockApplication.class, args);
	}

	@Override
	protected SpringApplicationBuilder configure(SpringApplicationBuilder builder) {
		return builder.sources(KurumistockApplication.class);
	}
}