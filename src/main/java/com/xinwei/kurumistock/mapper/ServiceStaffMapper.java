package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ServiceStaff;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Result;
import org.apache.ibatis.annotations.Results;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface ServiceStaffMapper {
    // ServiceStaff 的字段名是 employee_number，不能自动映射
    @Select("select * from service_staff where employee_number=#{id}")
    @Results(@Result(column = "employee_number", property = "employee_number"))
    public List<ServiceStaff> findServiceStaffById(String id);
}
