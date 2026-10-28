package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.Article;
import com.xinwei.kurumistock.security.CurrentUser;
import com.xinwei.kurumistock.service.ArticleService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@CrossOrigin(origins = "http://localhost:5173")
@RestController
@RequestMapping("/api/v1/articles")
public class ArticleController {

    private final ArticleService articleService;

    public ArticleController(ArticleService articleService) {
        this.articleService = articleService;
    }

    @GetMapping("/user/{userId}")
    public ResponseEntity<List<Article>> getUserArticles(@PathVariable Integer userId) {
        return ResponseEntity.ok(articleService.getUserArticles(userId));
    }

    @PostMapping
    public ResponseEntity<Article> createArticle(@RequestBody Article article) {
        return ResponseEntity.ok(articleService.createArticle(article));
    }

    @PutMapping("/{articleId}")
    public ResponseEntity<Article> updateArticle(@PathVariable Integer articleId, @RequestBody Article article) {
        Article existing = CurrentUser.requireOwned(articleService.getArticle(articleId), Article::getUserId);
        return ResponseEntity.ok(articleService.updateArticle(articleId, existing.getUserId(), article));
    }

    @DeleteMapping("/{articleId}")
    public ResponseEntity<Void> deleteArticle(@PathVariable Integer articleId) {
        Article existing = CurrentUser.requireOwned(articleService.getArticle(articleId), Article::getUserId);
        articleService.deleteArticle(articleId, existing.getUserId());
        return ResponseEntity.noContent().build();
    }

    @GetMapping("/export/{userId}")
    public ResponseEntity<String> exportUserArticles(@PathVariable Integer userId) {
        return ResponseEntity.ok(articleService.exportUserArticlesToTxt(userId));
    }
}