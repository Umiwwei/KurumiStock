package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.model.ChatFriendInfo;
import com.xinwei.kurumistock.model.ChatMessage;
import com.xinwei.kurumistock.model.FriendCheck;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class SocialMappersIT extends IntegrationTest {

    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired ChatFriendCheckMapper friendCheckMapper;
    @Autowired ChatFriendInfoMapper friendInfoMapper;
    @Autowired ChatMessageMapper chatMessageMapper;
    @Autowired ServiceStaffMapper serviceStaffMapper;
    @Autowired UserPredictMapper userPredictMapper;

    @Test
    void friendRequestLifecycle() {
        int alice = data.newUser().getUserId();
        int bob = data.newUser().getUserId();

        assertThat(friendCheckMapper.addCheck(bob, alice)).isEqualTo(1);
        List<FriendCheck> pending = friendCheckMapper.getCheckList(String.valueOf(bob));
        assertThat(pending).hasSize(1);
        assertThat(pending.get(0).getUserId()).isEqualTo(alice);

        assertThat(friendCheckMapper.ackCheck(alice, bob)).isEqualTo(1);
        assertThat(friendCheckMapper.getCheckList(String.valueOf(bob))).isEmpty();

        friendCheckMapper.addCheck(bob, alice);
        assertThat(friendCheckMapper.deleteCheck(alice, bob)).isEqualTo(1);
    }

    @Test
    void friendWindowsAndMessages() {
        int alice = data.newUser().getUserId();
        int bob = data.newUser().getUserId();

        int window = friendInfoMapper.getMaxWindow() + 1;
        assertThat(friendInfoMapper.makeFriend(alice, bob, window)).isEqualTo(1);
        assertThat(friendInfoMapper.makeFriend(bob, alice, window)).isEqualTo(1);
        assertThat(friendInfoMapper.getMaxWindow()).isEqualTo(window);

        assertThat(friendInfoMapper.updateFriendNickName("小 B", alice, bob)).isEqualTo(1);
        List<ChatFriendInfo> friends = friendInfoMapper.getFriendInfoByUserId(String.valueOf(alice));
        assertThat(friends).extracting(ChatFriendInfo::getFriendNickName).containsExactly("小 B");

        ChatMessage message = new ChatMessage();
        message.setWindowId(window);
        message.setSender("alice");
        message.setMessage("你好");
        message.setSendTime("2026-10-01 10:00");
        assertThat(chatMessageMapper.insert(message)).isEqualTo(1);
        assertThat(chatMessageMapper.getChatMessageByWindowId(String.valueOf(window)))
                .extracting(ChatMessage::getMessage).containsExactly("你好");

        assertThat(friendInfoMapper.deleteFriendInfo(bob, alice)).isEqualTo(1);
    }

    @Test
    void maxWindowIsZeroWhenNoFriendsExist() {
        jdbc.update("DELETE FROM friend_window_info");
        assertThat(friendInfoMapper.getMaxWindow()).isZero();
    }

    @Test
    void serviceStaff() {
        jdbc.update("INSERT INTO service_staff (employee_number, name, evaluate) VALUES (9001, '客服甲', 5)");
        assertThat(serviceStaffMapper.findServiceStaffById("9001")).singleElement()
                .satisfies(s -> {
                    assertThat(s.getEmployee_number()).isEqualTo(9001);
                    assertThat(s.getName()).isEqualTo("客服甲");
                });
    }

    @Test
    void predictions() {
        int userId = data.newUser().getUserId();
        assertThat(userPredictMapper.insertUserPredict("000001", userId, "up")).isEqualTo(1);
        // 再次下注会先删掉当天已有的记录
        assertThat(userPredictMapper.deleteTodayRecords(userId, "000001")).isEqualTo(1);

        jdbc.update("INSERT INTO user_predict (userId, stockNumber, direction, time) VALUES (?, '000001', 'down', now() - interval '1 day')", userId);
        assertThat(userPredictMapper.getUserPredict(String.valueOf(userId), "000001", "").getDirection()).isEqualTo("down");
    }
}
