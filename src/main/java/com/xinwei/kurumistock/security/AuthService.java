package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.mapper.UserAssetMapper;
import com.xinwei.kurumistock.mapper.UserManagementMapper;
import com.xinwei.kurumistock.mapper.UserMapper;
import com.xinwei.kurumistock.mapper.UserRoleMapper;
import com.xinwei.kurumistock.mapper.WxUserMapper;
import com.xinwei.kurumistock.model.User;
import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.model.UserRoleMapping;
import com.xinwei.kurumistock.service.FundsService;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Service
public class AuthService {

    private static final BigDecimal INITIAL_BALANCE = new BigDecimal("1000000");

    private final UserMapper userMapper;
    private final UserManagementMapper userManagementMapper;
    private final UserAssetMapper userAssetMapper;
    private final WxUserMapper wxUserMapper;
    private final UserRoleMapper userRoleMapper;
    private final PasswordEncoder passwordEncoder;
    private final TokenService tokenService;
    private final FundsService funds;

    public AuthService(UserMapper userMapper, UserManagementMapper userManagementMapper, UserAssetMapper userAssetMapper,
                       WxUserMapper wxUserMapper, UserRoleMapper userRoleMapper,
                       PasswordEncoder passwordEncoder, TokenService tokenService, FundsService funds) {
        this.userMapper = userMapper;
        this.userManagementMapper = userManagementMapper;
        this.userAssetMapper = userAssetMapper;
        this.wxUserMapper = wxUserMapper;
        this.userRoleMapper = userRoleMapper;
        this.passwordEncoder = passwordEncoder;
        this.tokenService = tokenService;
        this.funds = funds;
    }

    public AuthController.LoginResponse loginByEmail(String email, String password) {
        User user = email == null ? null : userMapper.findByEmail(email);
        if (user == null || password == null || !passwordEncoder.matches(password, user.getPassword())) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "邮箱或密码错误");
        }
        return responseFor(user);
    }

    public AuthController.LoginResponse loginByUsername(String username, String password) {
        User user = username == null ? null : userMapper.findByUsername(username);
        if (user == null || password == null || !passwordEncoder.matches(password, user.getPassword())) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "用户名或密码错误");
        }
        wxUserMapper.updateLastLoginTime(username);
        return responseFor(user);
    }

    /** 注册新用户：普通用户角色 + 初始资金 100 万（与演示账号一致）。 */
    @Transactional
    public AuthController.LoginResponse register(String username, String email, String password) {
        if (isBlank(username) || isBlank(email) || password == null || password.length() < 8) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "用户名、邮箱必填，密码至少 8 位");
        }
        if (userMapper.findByUsername(username) != null || userMapper.findByEmail(email) != null) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "用户名或邮箱已被注册");
        }
        User user = new User();
        user.setUsername(username.trim());
        user.setEmail(email.trim());
        user.setPassword(passwordEncoder.encode(password));
        userManagementMapper.insertUser(user);
        userRoleMapper.insertUserRole(new UserRoleMapping(user.getUserId(), 0));
        UserAsset asset = new UserAsset();
        asset.setUserId(user.getUserId());
        asset.setAccountBalance(INITIAL_BALANCE);
        asset.setTotalAssets(INITIAL_BALANCE);
        asset.setPositionValue(BigDecimal.ZERO);
        asset.setCreateTime(LocalDateTime.now());
        asset.setUpdateTime(LocalDateTime.now());
        userAssetMapper.insert(asset);
        funds.recordOpening(user.getUserId(), INITIAL_BALANCE);
        return responseFor(user);
    }

    private static boolean isBlank(String s) {
        return s == null || s.isBlank();
    }

    public AuthController.LoginResponse responseFor(User user) {
        UserRoleMapping role = userRoleMapper.getUserRole(user.getUserId());
        boolean admin = role != null && role.getRoleId() != null && role.getRoleId() != 0;
        String token = tokenService.issue(user.getUserId(), user.getUsername(), admin);
        String name = user.getNickname() != null ? user.getNickname() : user.getUsername();
        return new AuthController.LoginResponse(token, user.getUserId(), name, "", user.getEmail(), admin);
    }
}
