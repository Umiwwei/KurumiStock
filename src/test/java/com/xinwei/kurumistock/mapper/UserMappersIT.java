package com.xinwei.kurumistock.mapper;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.model.UserRoleMapping;
import com.xinwei.kurumistock.model.WxUser;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import java.math.BigDecimal;
import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;

class UserMappersIT extends IntegrationTest {

    @Autowired TestData data;
    @Autowired UserMapper userMapper;
    @Autowired UserManagementMapper userManagementMapper;
    @Autowired UserRoleMapper userRoleMapper;
    @Autowired UserAssetMapper userAssetMapper;
    @Autowired WxUserMapper wxUserMapper;

    @Test
    void userLookups() {
        User user = data.newUser();
        assertThat(user.getUserId()).isNotNull();

        assertThat(userMapper.findById(user.getUserId()).getUsername()).isEqualTo(user.getUsername());
        assertThat(userMapper.findByEmail(user.getEmail()).getUserId()).isEqualTo(user.getUserId());
        assertThat(userMapper.findByUsername(user.getUsername()).getEmail()).isEqualTo(user.getEmail());
        assertThat(userMapper.findAll()).extracting(User::getUserId).contains(user.getUserId());
        assertThat(userManagementMapper.findAllUsers()).extracting(User::getUserId).contains(user.getUserId());
    }

    @Test
    void userPageIsPaginated() {
        data.newUser();
        data.newUser();
        Page<User> page = userMapper.selectPage(new Page<>(1, 1), new QueryWrapper<>());
        assertThat(page.getRecords()).hasSize(1);
        assertThat(page.getTotal()).isGreaterThanOrEqualTo(2);
    }

    @Test
    void updateAndDeleteUser() {
        User user = data.newUser();
        user.setNickname("改名");
        assertThat(userManagementMapper.updateUser(user.getUserId(), user)).isEqualTo(1);
        assertThat(userMapper.findById(user.getUserId()).getNickname()).isEqualTo("改名");

        assertThat(userManagementMapper.deleteUser(user.getUserId())).isEqualTo(1);
        assertThat(userMapper.findById(user.getUserId())).isNull();
    }

    @Test
    void roles() {
        User user = data.newUser();
        userRoleMapper.insertUserRole(new UserRoleMapping(user.getUserId(), 0));
        assertThat(userRoleMapper.getUserRole(user.getUserId()).getRoleName()).isEqualTo("用户");

        userRoleMapper.updateUserRole(user.getUserId(), 1);
        assertThat(userRoleMapper.getUserRole(user.getUserId()).getRoleName()).isEqualTo("管理员");
        assertThat(userRoleMapper.getAllUserRoles()).extracting(UserRoleMapping::getUserId).contains(user.getUserId());

        userRoleMapper.deleteUserRole(user.getUserId());
        assertThat(userRoleMapper.getUserRole(user.getUserId())).isNull();
    }

    @Test
    void assets() {
        User user = data.newUser();
        UserAsset asset = new UserAsset();
        asset.setUserId(user.getUserId());
        asset.setAccountBalance(new BigDecimal("1000.00"));
        asset.setTotalAssets(new BigDecimal("1000.00"));
        asset.setPositionValue(BigDecimal.ZERO);
        asset.setCreateTime(LocalDateTime.now());
        asset.setUpdateTime(LocalDateTime.now());
        userAssetMapper.insert(asset);
        assertThat(asset.getAssetId()).isNotNull();

        asset.setAccountBalance(new BigDecimal("500.00"));
        userAssetMapper.update(asset);
        assertThat(userAssetMapper.findByUserId(user.getUserId()).getAccountBalance()).isEqualByComparingTo("500");

        userAssetMapper.deleteByUserId(user.getUserId());
        assertThat(userAssetMapper.findByUserId(user.getUserId())).isNull();
    }

    @Test
    void wxUser() {
        assertThat(wxUserMapper.insertUser("wx_user_test", "hash", "wx@test.local")).isTrue();
        WxUser wxUser = wxUserMapper.findUserByUsername("wx_user_test");
        assertThat(wxUser.getUsername()).isEqualTo("wx_user_test");
        assertThat(wxUser.getUser_id()).isNotNull();

        wxUserMapper.updateLastLoginTime("wx_user_test");
        assertThat(userMapper.findByUsername("wx_user_test").getLastLoginTime()).isNotNull();
    }
}
