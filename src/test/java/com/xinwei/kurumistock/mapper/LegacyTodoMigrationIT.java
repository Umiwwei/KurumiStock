package com.xinwei.kurumistock.mapper;

import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;

import java.io.IOException;
import java.nio.charset.StandardCharsets;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * V6：没有所有者的历史待办归给 ID 最小的管理员。Flyway 在启动时已经跑过一次（那时库里还没有这些数据），
 * 这里在测试事务里把同一段 SQL 再执行一遍，验证它的效果、幂等性和没有管理员时的行为。
 */
class LegacyTodoMigrationIT extends IntegrationTest {

    @Autowired JdbcTemplate jdbc;
    @Autowired TestData data;

    @Test
    void legacyTodosGoToTheLowestAdminAndRerunIsANoOp() throws IOException {
        int admin1 = admin();
        int admin2 = admin();
        int user = data.newUser().getUserId();
        jdbc.update("INSERT INTO user_role_mapping (user_id, role_id) VALUES (?, 0)", user);
        // 角色表里有、但用户已经不在的管理员不算
        int ghost = jdbc.queryForObject("SELECT coalesce(min(user_id), 0) - 1 FROM users", Integer.class);
        jdbc.update("INSERT INTO user_role_mapping (user_id, role_id) VALUES (?, 1)", ghost);
        int expected = jdbc.queryForObject("SELECT min(m.user_id) FROM user_role_mapping m JOIN users u "
                + "ON u.user_id = m.user_id WHERE m.role_id <> 0", Integer.class);
        assertThat(expected).isLessThanOrEqualTo(Math.min(admin1, admin2));

        int legacy = todo(null);
        int owned = todo(user);

        migrate();
        assertThat(owner(legacy)).isEqualTo(expected);
        assertThat(owner(owned)).as("已经有所有者的不动").isEqualTo(user);

        // 再执行一次：已经归属的不再改动
        jdbc.update("UPDATE project_todo SET user_id = ? WHERE id = ?", admin2, legacy);
        migrate();
        assertThat(owner(legacy)).isEqualTo(admin2);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM project_todo WHERE user_id IS NULL", Integer.class)).isZero();
    }

    @Test
    void withoutAnyAdminLegacyTodosStayUnowned() throws IOException {
        // 测试事务里清掉所有管理员（结束时回滚）
        jdbc.update("UPDATE user_role_mapping SET role_id = 0");
        int legacy = todo(null);

        migrate();

        assertThat(jdbc.queryForObject("SELECT user_id FROM project_todo WHERE id = ?", Integer.class, legacy)).isNull();
    }

    private void migrate() throws IOException {
        jdbc.execute(new ClassPathResource("db/migration/V6__assign_legacy_todos_to_admin.sql")
                .getContentAsString(StandardCharsets.UTF_8));
    }

    private int admin() {
        int id = data.newUser().getUserId();
        jdbc.update("INSERT INTO user_role_mapping (user_id, role_id) VALUES (?, 1) "
                + "ON CONFLICT (user_id) DO UPDATE SET role_id = 1", id);
        return id;
    }

    private int todo(Integer owner) {
        return jdbc.queryForObject("INSERT INTO project_todo (user_id, title, status) VALUES (?, 't', 'waiting') RETURNING id",
                Integer.class, owner);
    }

    private Integer owner(int todo) {
        return jdbc.queryForObject("SELECT user_id FROM project_todo WHERE id = ?", Integer.class, todo);
    }
}
