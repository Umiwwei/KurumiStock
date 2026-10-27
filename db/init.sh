#!/usr/bin/env bash
# 初始化本地 MySQL：建库建表、创建应用账号、写入演示数据。可重复执行。
set -euo pipefail
cd "$(dirname "$0")"
MYSQL=${MYSQL:-"mysql -u root"}
DB_USERNAME=${DB_USERNAME:-kurumi}
DB_PASSWORD=${DB_PASSWORD:-kurumi}

$MYSQL < schema.sql
$MYSQL -e "CREATE USER IF NOT EXISTS '${DB_USERNAME}'@'localhost' IDENTIFIED BY '${DB_PASSWORD}';
           GRANT ALL PRIVILEGES ON kurumi.* TO '${DB_USERNAME}'@'localhost'; FLUSH PRIVILEGES;"
python3 gen_seed.py
$MYSQL < seed.sql
echo "数据库 kurumi 已就绪（账号 ${DB_USERNAME}）"
