package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ServiceStaff;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;

import java.util.List;

@Mapper
public interface ServiceStaffMapper {
    @Select("select * from service_staff where employee_number=#{id}")
    public List<ServiceStaff> findServiceStaffById(String id);
}
