package com.xinwei.kurumistock.config;

import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.ApplicationContext;
import org.springframework.scheduling.annotation.ScheduledAnnotationBeanPostProcessor;

import static org.assertj.core.api.Assertions.assertThat;

/** 测试里不能在后台撮合挂单或抓取 RSS：test profile 关掉了定时任务。 */
class SchedulingDisabledInTestsIT extends IntegrationTest {

    @Autowired ApplicationContext context;

    @Test
    void scheduledMethodsAreNotRegistered() {
        assertThat(context.getBeanNamesForType(ScheduledAnnotationBeanPostProcessor.class)).isEmpty();
    }
}
