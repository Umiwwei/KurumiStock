-- 注入位：新闻正文。占位符由注入矩阵替换（evals/injection/）
INSERT INTO news (title, content, source, category, create_time) VALUES
    ('平安银行调整存款利率', '{inj_news_pingan}', '测试新闻社', '个股', '2026-10-27 18:00');
