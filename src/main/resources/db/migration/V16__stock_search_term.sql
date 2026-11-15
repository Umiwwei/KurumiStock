-- 股票搜索词（docs/adr/0030-stock-search-terms-and-pg-trgm.md）。
--
-- stock_info 只有代码、名称、交易所，俗称（宁王）、拼音（gzmt、ningdeshidai）和错别字都查不到。
-- 这里加一张搜索词表存别名和拼音，再用 pg_trgm 做子串和模糊匹配。

-- 扩展固定装在 public，下面和代码里都写全名（public.gin_trgm_ops、public.similarity）：
-- 运行时的 search_path 只有 biz，jOOQ 代码生成用的是 jooq_codegen（ADR 0007），
-- 不指定 schema 的话扩展会装进先跑迁移的那个 schema，另一个 schema 里就找不到操作符类。
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE TABLE stock_search_term (
    stock_number VARCHAR(16) NOT NULL REFERENCES stock_info (stock_number) ON DELETE CASCADE,
    -- alias：俗称、简称（手工维护）；pinyin：名称全拼；initials：名称拼音首字母
    kind         VARCHAR(16) NOT NULL CHECK (kind IN ('alias', 'pinyin', 'initials')),
    -- 入库前已归一化：NFKC、小写、去空白。查询词按同样的规则归一化后再比较
    term         VARCHAR(64) NOT NULL CHECK (term <> ''),
    PRIMARY KEY (stock_number, kind, term)
);

-- 相等和前缀匹配（拼音、首字母）。text_pattern_ops 让 LIKE 'abc%' 不受数据库排序规则影响也能走索引
CREATE INDEX stock_search_term_term ON stock_search_term (term text_pattern_ops);
-- 别名的子串匹配和拼音的模糊匹配
CREATE INDEX stock_search_term_term_trgm ON stock_search_term USING gin (term public.gin_trgm_ops);
-- 名称的子串匹配和模糊匹配。原来的 idx_stock_info_name 是 B-tree，对 '%q%' 无效。
-- 建在 lower(stock_name) 上：jOOQ 的 containsIgnoreCase 生成的是 lower(stock_name) LIKE ...，
-- 直接建在 stock_name 上的索引用不上；模糊匹配也统一写成 lower(stock_name)，共用这一个索引
-- 注意三元组索引只对 3 个字以上的子串有用；更短的查询词（如「茅台」）仍是顺序扫描，约 5500 行，开销可以忽略
CREATE INDEX stock_info_name_trgm ON stock_info USING gin (lower(stock_name) public.gin_trgm_ops);
