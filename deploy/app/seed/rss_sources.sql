-- 生产部署的 RSS 源（prod 配置不装演示数据）。幂等：按 url 判断，已存在就跳过；与 db/demo/afterMigrate.sql 同两个源。
-- 维护者已确认（2026-11-02）：沿用 BBC Business / Hacker News，只存标题、摘要和链接，不抓全文。
INSERT INTO biz.rss_sources (name, url, category, language)
SELECT v.name, v.url, v.category, v.language
FROM (VALUES
    ('BBC Business', 'https://feeds.bbci.co.uk/news/business/rss.xml', '财经', 'en'),
    ('Hacker News', 'https://hnrss.org/frontpage', '科技', 'en')
) AS v(name, url, category, language)
WHERE NOT EXISTS (SELECT 1 FROM biz.rss_sources s WHERE s.url = v.url);
