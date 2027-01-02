package com.camp.board;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import java.util.List;

@RestController
@RequestMapping("/api/articles")
public class ArticleController {
    @GetMapping
    public List<Article> list(@RequestParam(required = false) String keyword) { return List.of(); }

    @GetMapping("/{id}")
    public ResponseEntity<Article> get(@PathVariable Long id) { return null; }

    @PostMapping
    public ResponseEntity<Article> create(@RequestBody ArticleRequest request) { return null; }

    @DeleteMapping("/{id}")
    public void delete(@PathVariable Long id) { }
}
