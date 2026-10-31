-- 待办改成每人各自一份之后，之前写入的待办没有所有者（user_id 为空）。
-- 维护者决定：把它们归给 ID 最小的管理员（见 PR #43）。会写入数据。
--
-- 管理员按 security.md 的约定判断：user_role_mapping.role_id 不是 0，并且 users 里有这个用户。
--
-- 幂等：只改 user_id 仍为空的行，重复执行不会再改动已经归属的待办。
-- 没有管理员账户时（比如一个空库）什么都不改，这些待办保持 user_id 为空；
-- 应用里对 user_id 为空的待办有兜底：只有管理员能看到和修改，所以以后建了管理员也能处理它们。
UPDATE project_todo
SET user_id = (SELECT min(m.user_id)
               FROM user_role_mapping m
               JOIN users u ON u.user_id = m.user_id
               WHERE m.role_id <> 0)
WHERE user_id IS NULL
  AND EXISTS (SELECT 1
              FROM user_role_mapping m
              JOIN users u ON u.user_id = m.user_id
              WHERE m.role_id <> 0);
