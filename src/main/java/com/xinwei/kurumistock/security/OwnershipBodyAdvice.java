package com.xinwei.kurumistock.security;

import org.springframework.beans.BeanWrapper;
import org.springframework.beans.PropertyAccessorFactory;
import org.springframework.core.MethodParameter;
import org.springframework.http.HttpInputMessage;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.RequestBodyAdviceAdapter;

import java.lang.reflect.Type;

/** 处理 {@link UserOwned} 请求体里的 userId：缺省时填成当前用户，填了别人则拒绝。 */
@ControllerAdvice
public class OwnershipBodyAdvice extends RequestBodyAdviceAdapter {

    private static final String PROPERTY = "userId";

    @Override
    public boolean supports(MethodParameter parameter, Type targetType,
                            Class<? extends HttpMessageConverter<?>> converterType) {
        return parameter.getParameterType().isAnnotationPresent(UserOwned.class);
    }

    @Override
    public Object afterBodyRead(Object body, HttpInputMessage inputMessage, MethodParameter parameter,
                                Type targetType, Class<? extends HttpMessageConverter<?>> converterType) {
        Integer current = CurrentUser.idOrNull();
        BeanWrapper bean = PropertyAccessorFactory.forBeanPropertyAccess(body);
        if (current == null || !bean.isReadableProperty(PROPERTY)) {
            return body;
        }
        Object claimed = bean.getPropertyValue(PROPERTY);
        boolean missing = claimed == null || "0".equals(String.valueOf(claimed));
        if (missing) {
            bean.setPropertyValue(PROPERTY, current);
        } else {
            CurrentUser.checkOwner(claimed);
        }
        return body;
    }
}
