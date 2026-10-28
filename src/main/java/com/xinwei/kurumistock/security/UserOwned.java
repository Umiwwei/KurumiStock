package com.xinwei.kurumistock.security;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * 标记带 userId 属性的请求体类型。请求体为空的 userId 会被填成当前用户；
 * 填了别人的 userId 时返回 403（管理员除外）。见 {@link OwnershipBodyAdvice}。
 */
@Target(ElementType.TYPE)
@Retention(RetentionPolicy.RUNTIME)
public @interface UserOwned {
}
