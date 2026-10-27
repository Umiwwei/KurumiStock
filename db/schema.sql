-- KurumiStock 数据库结构
-- 原数据库已丢失，本文件根据 mapper 中的 SQL 与 model 实体类反推重建。
-- 用法: mysql -u root < db/schema.sql

CREATE DATABASE IF NOT EXISTS kurumi DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE kurumi;

-- ---------------------------------------------------------------- 用户与权限
CREATE TABLE IF NOT EXISTS users (
    user_id             INT AUTO_INCREMENT PRIMARY KEY,
    username            VARCHAR(64)  NOT NULL UNIQUE,
    email               VARCHAR(128) UNIQUE,
    password            VARCHAR(128) NOT NULL,
    nickname            VARCHAR(64),
    avatar_url          VARCHAR(255),
    reset_token         VARCHAR(128),
    reset_token_expires DATETIME,
    register_time       DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_login_time     DATETIME,
    status              VARCHAR(32) DEFAULT 'active'
);

-- role_id: 0 = 用户, 其他 = 管理员
CREATE TABLE IF NOT EXISTS user_role_mapping (
    user_id INT PRIMARY KEY,
    role_id INT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_articles (
    article_id  INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    title       VARCHAR(255),
    content     TEXT,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    status      VARCHAR(16) DEFAULT 'draft',
    INDEX idx_user (user_id)
);

-- type: survey / complaint
CREATE TABLE IF NOT EXISTS feedback (
    feedback_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    type        VARCHAR(32),
    content     TEXT,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 猜涨跌
CREATE TABLE IF NOT EXISTS user_predict (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    userId      INT NOT NULL,
    stockNumber VARCHAR(16) NOT NULL,
    direction   VARCHAR(16),
    time        DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_user_stock (userId, stockNumber)
);

-- ---------------------------------------------------------------- 行情
CREATE TABLE IF NOT EXISTS stock_info (
    stock_number   VARCHAR(16) PRIMARY KEY,
    stock_name     VARCHAR(64),
    exchange_place VARCHAR(32),
    INDEX idx_name (stock_name)
);

CREATE TABLE IF NOT EXISTS stock_data_history (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    stock_number    VARCHAR(16) NOT NULL,
    get_time        DATETIME NOT NULL,
    open_price      DECIMAL(12, 3),
    close_price     DECIMAL(12, 3),
    highest_price   DECIMAL(12, 3),
    lowest_price    DECIMAL(12, 3),
    turnover        BIGINT,
    turnover_price  DECIMAL(20, 2),
    amplitude       DECIMAL(10, 3),
    price_amplitude DECIMAL(10, 3),
    price_change    DECIMAL(10, 3),
    turnover_rate   DECIMAL(10, 3),
    UNIQUE KEY uk_stock_time (stock_number, get_time)
);

CREATE TABLE IF NOT EXISTS stock_data_realtime (
    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    stock_number  VARCHAR(16) NOT NULL,
    get_time      DATETIME NOT NULL,
    new_price     DECIMAL(12, 3),
    buy_vol       BIGINT,
    sell_vol      BIGINT,
    turnover_rate DECIMAL(10, 3),
    INDEX idx_stock_time (stock_number, get_time)
);

-- ---------------------------------------------------------------- 交易与持仓
CREATE TABLE IF NOT EXISTS user_assets (
    asset_id        INT AUTO_INCREMENT PRIMARY KEY,
    user_id         INT NOT NULL UNIQUE,
    account_balance DECIMAL(18, 2) DEFAULT 0,
    total_assets    DECIMAL(18, 2) DEFAULT 0,
    position_value  DECIMAL(18, 2) DEFAULT 0,
    update_time     DATETIME,
    create_time     DATETIME
);

CREATE TABLE IF NOT EXISTS user_positions (
    position_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    symbol      VARCHAR(16) NOT NULL,
    quantity    DECIMAL(18, 2),
    entry_price DECIMAL(12, 3),
    entry_time  DATETIME,
    status      VARCHAR(16),
    INDEX idx_user (user_id)
);

CREATE TABLE IF NOT EXISTS user_pick_stock (
    stock_number    VARCHAR(16) NOT NULL,
    user_id         INT NOT NULL,
    pick_time       DATETIME,
    importance_rate INT DEFAULT 0,
    PRIMARY KEY (user_id, stock_number)
);

-- order_type: MARKET/LIMIT/STOP, side: BUY/SELL, status: PENDING/EXECUTED/CANCELLED
CREATE TABLE IF NOT EXISTS trade_orders (
    order_id    INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    symbol      VARCHAR(16) NOT NULL,
    order_type  VARCHAR(16),
    side        VARCHAR(8),
    quantity    DECIMAL(18, 2),
    price       DECIMAL(12, 3),
    status      VARCHAR(16),
    create_time DATETIME,
    limit_price DECIMAL(12, 3),
    INDEX idx_user (user_id)
);

CREATE TABLE IF NOT EXISTS pending_orders (
    pending_order_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id          INT NOT NULL,
    stock_number     VARCHAR(16) NOT NULL,
    side             VARCHAR(8),
    quantity         DECIMAL(18, 2),
    limit_price      DECIMAL(12, 3),
    status           VARCHAR(16),
    create_time      DATETIME,
    update_time      DATETIME,
    INDEX idx_user (user_id)
);

CREATE TABLE IF NOT EXISTS trade_records (
    trade_id    INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    symbol      VARCHAR(16),
    order_type  VARCHAR(16),
    trade_type  VARCHAR(16),
    quantity    DECIMAL(18, 2),
    price       DECIMAL(12, 3),
    total_value DECIMAL(20, 2),
    trade_time  DATETIME,
    status      VARCHAR(16),
    remarks     VARCHAR(255),
    INDEX idx_user (user_id)
);

-- ---------------------------------------------------------------- 客服 / 聊天
CREATE TABLE IF NOT EXISTS service_staff (
    employee_number INT PRIMARY KEY,
    name            VARCHAR(64),
    evaluate        INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS friend_check (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    userId      INT NOT NULL,
    friendId    INT NOT NULL,
    checkStatue VARCHAR(16)
);

CREATE TABLE IF NOT EXISTS friend_window_info (
    userId         INT NOT NULL,
    friendId       INT NOT NULL,
    messageWindow  INT NOT NULL,
    friendNickName VARCHAR(64),
    PRIMARY KEY (userId, friendId)
);

CREATE TABLE IF NOT EXISTS friend_window_message (
    id        INT AUTO_INCREMENT PRIMARY KEY,
    window_id INT NOT NULL,
    sender    VARCHAR(64),
    message   TEXT,
    send_time VARCHAR(32),
    INDEX idx_window (window_id)
);

-- ---------------------------------------------------------------- 论坛
CREATE TABLE IF NOT EXISTS forum_posts (
    post_id         INT AUTO_INCREMENT PRIMARY KEY,
    user_id         INT NOT NULL,
    title           VARCHAR(255),
    content         TEXT,
    category        VARCHAR(64),
    tags            VARCHAR(255),
    view_count      INT DEFAULT 0,
    comment_count   INT DEFAULT 0,
    like_count      INT DEFAULT 0,
    create_time     DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_reply_time DATETIME,
    status          VARCHAR(16) DEFAULT 'normal'
);

CREATE TABLE IF NOT EXISTS forum_comments (
    comment_id        INT AUTO_INCREMENT PRIMARY KEY,
    post_id           INT NOT NULL,
    user_id           INT NOT NULL,
    content           TEXT,
    parent_comment_id INT,
    reply_user_id     INT,
    like_count        INT DEFAULT 0,
    create_time       DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_post (post_id)
);

CREATE TABLE IF NOT EXISTS post_likes (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    post_id     INT NOT NULL,
    user_id     INT NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_post_user (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS comment_likes (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    comment_id  INT NOT NULL,
    user_id     INT NOT NULL,
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_comment_user (comment_id, user_id)
);

-- ---------------------------------------------------------------- 新闻 / RSS
CREATE TABLE IF NOT EXISTS news (
    news_id         INT AUTO_INCREMENT PRIMARY KEY,
    title           VARCHAR(255),
    content         TEXT,
    source          VARCHAR(128),
    author          VARCHAR(64),
    category        VARCHAR(64),
    keywords        VARCHAR(255),
    create_time     DATETIME DEFAULT CURRENT_TIMESTAMP,
    update_time     DATETIME DEFAULT CURRENT_TIMESTAMP,
    sentiment       VARCHAR(16),
    read_count      INT DEFAULT 0,
    recommend_score DECIMAL(6, 3) DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rss_sources (
    source_id         INT AUTO_INCREMENT PRIMARY KEY,
    name              VARCHAR(128) NOT NULL,
    url               VARCHAR(512) NOT NULL,
    category          VARCHAR(64),
    is_active         TINYINT(1) DEFAULT 1,
    last_fetch_time   DATETIME,
    create_time       DATETIME DEFAULT CURRENT_TIMESTAMP,
    update_time       DATETIME DEFAULT CURRENT_TIMESTAMP,
    source_type       VARCHAR(32) DEFAULT 'rss',
    language          VARCHAR(16),
    reliability_score DECIMAL(4, 2) DEFAULT 1,
    error_count       INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rss_articles (
    article_id    BIGINT AUTO_INCREMENT PRIMARY KEY,
    source_id     INT,
    title         VARCHAR(512),
    link          VARCHAR(768),
    description   TEXT,
    content       MEDIUMTEXT,
    publish_date  DATETIME,
    fetch_date    DATETIME,
    category      VARCHAR(64),
    tags          VARCHAR(255),
    author        VARCHAR(128),
    language      VARCHAR(16),
    word_count    INT,
    quality_score DECIMAL(6, 3),
    is_important  TINYINT(1) DEFAULT 0,
    INDEX idx_link (link)
);

CREATE TABLE IF NOT EXISTS rss_fetch_logs (
    log_id            BIGINT AUTO_INCREMENT PRIMARY KEY,
    source_id         INT,
    fetch_time        DATETIME,
    status            VARCHAR(16),
    articles_fetched  INT,
    error_message     TEXT,
    execution_time_ms INT
);

-- ---------------------------------------------------------------- 天气 / 待办
CREATE TABLE IF NOT EXISTS city_info (
    city_name VARCHAR(32) PRIMARY KEY,
    city_key  VARCHAR(16) NOT NULL
);

CREATE TABLE IF NOT EXISTS weather_data (
    id               BIGINT AUTO_INCREMENT PRIMARY KEY,
    city_name        VARCHAR(32),
    city_key         VARCHAR(16),
    date             DATE,
    parent           VARCHAR(32),
    temperature_high VARCHAR(16),
    temperature_low  VARCHAR(16),
    humidity         VARCHAR(16),
    pm25             INT,
    pm10             INT,
    air_quality      VARCHAR(16),
    wind_direction   VARCHAR(16),
    wind_level       VARCHAR(16),
    weather_type     VARCHAR(16),
    aqi              INT,
    sunrise          TIME,
    sunset           TIME,
    notice           VARCHAR(255),
    created_at       DATETIME,
    updated_at       DATETIME,
    UNIQUE KEY uk_city_date (city_key, date)
);

CREATE TABLE IF NOT EXISTS project_todo (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id     BIGINT,
    parent_id   VARCHAR(64),
    object_id   VARCHAR(64),
    title       VARCHAR(255),
    content     TEXT,
    type        VARCHAR(32),
    limit_time  DATETIME,
    end_tag     INT DEFAULT 0,
    begin_time  DATETIME,
    end_time    DATETIME,
    status      VARCHAR(32),
    creator     VARCHAR(64),
    creator_id  VARCHAR(64),
    create_time DATETIME
);
