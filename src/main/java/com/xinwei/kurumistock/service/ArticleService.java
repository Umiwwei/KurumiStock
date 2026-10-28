package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.mapper.ArticleMapper;
import com.xinwei.kurumistock.model.Article;
import org.springframework.stereotype.Service;
import java.util.List;
import java.util.stream.Collectors;

@Service
public class ArticleService {

    private final ArticleMapper articleMapper;

    public ArticleService(ArticleMapper articleMapper) {
        this.articleMapper = articleMapper;
    }

    public List<Article> getUserArticles(Integer userId) {
        return articleMapper.findByUserId(userId);
    }

    public Article createArticle(Article article) {
        article.setStatus("draft");
        articleMapper.insertArticle(article);
        return article;
    }

    public Article getArticle(Integer articleId) {
        return articleMapper.findById(articleId);
    }

    /** 调用方需先确认文章属于 ownerId（见 CurrentUser.requireOwned）。 */
    public Article updateArticle(Integer articleId, Integer ownerId, Article article) {
        articleMapper.updateArticle(articleId, ownerId, article);
        return articleMapper.findById(articleId);
    }

    public void deleteArticle(Integer articleId, Integer ownerId) {
        articleMapper.deleteArticle(articleId, ownerId);
    }

    public String exportUserArticlesToTxt(Integer userId) {
        List<Article> articles = articleMapper.findByUserId(userId);
        return articles.stream()
                .map(article -> String.format("Title: %s\nContent: %s\nStatus: %s\nCreate Time: %s\n\n",
                        article.getTitle(),
                        article.getContent(),
                        article.getStatus(),
                        article.getCreateTime()))
                .collect(Collectors.joining());
    }
}