#ifndef MOVIE_STORES_H
#define MOVIE_STORES_H

#include <stdbool.h>
#include <stddef.h>

enum { USERS = 943, MOVIES = 1682, HIGH = 4 };
typedef struct { int u, m, r, t; } Rating;
typedef struct { int movie, score; } Item;
typedef struct { Rating row; int next; } Node;
typedef enum { ARRAY, HASH, SORTED, INDEXED, STORE_COUNT } Kind;

typedef struct {
    Kind kind;
    int n, buckets;
    Rating *rows;                   /* 顺序表、有序表 */
    Node *pool;                     /* 哈希节点池，next 为同桶下标 */
    int *head;
    int *offset, *positions, *votes; /* 用户分段索引、增量高分计数 */
    const int *entity;               /* 四种结构共用的只读影片映射，NULL 表示按编号 */
} Store;

/* 输入记录已按 (u,m) 去重并校验范围。每个结构持有独立的评分副本。 */
bool store_init(Store *s, Kind kind, const Rating *rows, int n);
void store_free(Store *s);
size_t store_bytes(const Store *s);
int store_get(const Store *s, int u, int m); /* 未找到返回 0 */
bool store_update(Store *s, int u, int m, int rating);
/* 调用方提供至多 MOVIES 项的缓冲区。返回实际写入项数。 */
int store_filter(const Store *s, int u, int threshold, Item out[MOVIES]);
int store_top(const Store *s, int u, int k, Item *out);

static inline const Rating *store_at(const Store *s, int i) {
    return s->rows ? &s->rows[i] : &s->pool[i].row;
}

#endif
