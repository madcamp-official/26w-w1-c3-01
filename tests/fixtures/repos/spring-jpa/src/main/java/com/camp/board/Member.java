package com.camp.board;

import jakarta.persistence.*;
import java.util.List;

@Entity
@Table(name = "members")
public class Member {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, unique = true)
    private String email;

    private String nickname;

    @OneToMany(mappedBy = "writer")
    private List<Article> articles;
}
