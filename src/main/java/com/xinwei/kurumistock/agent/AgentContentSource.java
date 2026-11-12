package com.xinwei.kurumistock.agent;

import java.lang.annotation.ElementType;
import java.lang.annotation.Inherited;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/** 返回内容的来源，而不是接口服务器的可信程度。进入 Python 的策略字段由服务契约生成。 */
@Retention(RetentionPolicy.RUNTIME)
@Target({ElementType.TYPE, ElementType.METHOD})
@Inherited
public @interface AgentContentSource {
    String value();
}
