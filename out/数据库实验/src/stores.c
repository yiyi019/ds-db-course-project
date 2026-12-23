#include "stores.h"
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static int compare_key(const void *left, const void *right) {
    const Rating *a = left, *b = right;
    return a->u != b->u ? a->u - b->u : a->m - b->m;
}

static int bucket(const Store *s, int u, int m) {
    uint32_t h = (uint32_t)u * UINT32_C(2654435761) ^ (uint32_t)m * UINT32_C(2246822519);
    return (int)(h % (uint32_t)s->buckets);
}

void store_free(Store *s) {
    free(s->rows);
    free(s->pool);
    free(s->head);
    free(s->offset);
    free(s->positions);
    free(s->votes);
    *s = (Store){0};
}

bool store_init(Store *s, Kind kind, const Rating *rows, int n) {
    *s = (Store){.kind = kind, .n = n};
    if (!rows || n < 1 || n > USERS * MOVIES || (unsigned)kind >= STORE_COUNT) return false;
    if (kind == ARRAY || kind == SORTED) {
        s->rows = malloc((size_t)n * sizeof *s->rows);
        if (!s->rows) return false;
        memcpy(s->rows, rows, (size_t)n * sizeof *rows);
        if (kind == SORTED) qsort(s->rows, (size_t)n, sizeof *rows, compare_key);
        return true;
    }
    s->buckets = n * 4 / 3 + 1;
    s->head = calloc((size_t)s->buckets, sizeof *s->head);
    s->pool = calloc((size_t)n, sizeof *s->pool);
    if (!s->head || !s->pool) goto fail;
    for (int j = 0; j < s->buckets; ++j) s->head[j] = -1;
    for (int i = 0; i < n; ++i) {
        int j = bucket(s, rows[i].u, rows[i].m);
        s->pool[i] = (Node){rows[i], s->head[j]};
        s->head[j] = i;
    }
    if (kind == INDEXED) {
        s->offset = calloc(USERS + 2, sizeof *s->offset);
        s->positions = calloc((size_t)n, sizeof *s->positions);
        s->votes = calloc(MOVIES + 1, sizeof *s->votes);
        if (!s->offset || !s->positions || !s->votes) goto fail;
        /* 前缀和定位每位用户的下标区间，评分只保存在节点池里。 */
        for (int i = 0; i < n; ++i) {
            ++s->offset[rows[i].u + 1];
            if (rows[i].r >= HIGH) ++s->votes[rows[i].m];
        }
        for (int u = 1; u <= USERS + 1; ++u) s->offset[u] += s->offset[u - 1];
        int cursor[USERS + 1];
        memcpy(cursor, s->offset, sizeof cursor);
        for (int i = 0; i < n; ++i) s->positions[cursor[rows[i].u]++] = i;
    }
    return true;
fail:
    store_free(s);
    return false;
}

/* 只统计常驻动态数组的实际申请字节，临时结果和构建工作区不计入。 */
size_t store_bytes(const Store *s) {
    if (s->rows) return (size_t)s->n * sizeof *s->rows;
    size_t bytes = (size_t)s->n * sizeof *s->pool + (size_t)s->buckets * sizeof *s->head;
    if (s->kind == INDEXED) bytes += (USERS + 2 + s->n + MOVIES + 1) * sizeof(int);
    return bytes;
}

/* 在合法编号范围内，联合键与 (u,m) 的字典序一致，不额外存储键。 */
static inline int key(int u, int m) {
    return u * (MOVIES + 1) + m;
}

/* 每步将候选区间缩小到原长度的一半（向上取整）。允许返回尾后位置。 */
static int lower_bound(const Store *s, int u, int m) {
    int target = key(u, m), first = 0;
    for (int len = s->n; len > 1; len -= len / 2) {
        int half = len / 2;
        const Rating *p = &s->rows[first + half - 1];
        if (key(p->u, p->m) < target) first += half;
    }
    const Rating *p = &s->rows[first];
    return first + (key(p->u, p->m) < target);
}

/* 每四条记录一次判断。按位或让四次比较独立进行，命中后逐条核对，尾部单独处理。 */
static inline bool any_user(int u, int a, int b, int c, int d) {
    return (a == u) | (b == u) | (c == u) | (d == u);
}

static Rating *array_find(const Store *s, int u, int m) {
    Rating *rows = s->rows;
    int i = 0;
    for (; i + 3 < s->n; i += 4) {
        const Rating *r = rows + i;
        if (any_user(u, r[0].u, r[1].u, r[2].u, r[3].u)) {
            for (int j = i; j < i + 4; ++j)
                if (rows[j].u == u && rows[j].m == m) return &rows[j];
        }
    }
    for (; i < s->n; ++i)
        if (rows[i].u == u && rows[i].m == m) return &rows[i];
    return NULL;
}

static Rating *sorted_find(const Store *s, int u, int m) {
    int i = lower_bound(s, u, m);
    if (i == s->n) return NULL;
    Rating *p = &s->rows[i];
    return p->u == u && p->m == m ? p : NULL;
}

/* 直接返回命中节点的评分地址，读写双方都不再按下标重新定位。 */
static inline Rating *hash_find(const Store *s, int u, int m) {
    int i = s->head[bucket(s, u, m)];
    while (i != -1) {
        Node *p = &s->pool[i];
        if (p->row.u == u && p->row.m == m) return &p->row;
        i = p->next;
    }
    return NULL;
}

/* 哈希路径在调用处直接查桶，顺序表和有序表只在这里分派一次。 */
static Rating *plain_find(const Store *s, int u, int m) {
    return s->kind == SORTED ? sorted_find(s, u, m) : array_find(s, u, m);
}

int store_get(const Store *s, int u, int m) {
    if (u < 1 || u > USERS || m < 1 || m > MOVIES) return 0;
    const Rating *p = s->pool ? hash_find(s, u, m) : plain_find(s, u, m);
    return p ? p->r : 0;
}

bool store_update(Store *s, int u, int m, int rating) {
    if (u < 1 || u > USERS || m < 1 || m > MOVIES || rating < 1 || rating > 5) return false;
    Rating *p = s->pool ? hash_find(s, u, m) : plain_find(s, u, m);
    if (!p) return false;
    if (s->votes) s->votes[m] += (rating >= HIGH) - (p->r >= HIGH);
    p->r = rating;
    return true;
}

static int array_filter(const Store *s, int u, int threshold, Item *out) {
    int count = 0;
    int i = 0;
    for (; i + 3 < s->n; i += 4) {
        const Rating *r = s->rows + i;
        if (!any_user(u, r[0].u, r[1].u, r[2].u, r[3].u)) continue;
        for (int j = i; j < i + 4; ++j) {
            const Rating *p = &s->rows[j];
            if (p->u == u && p->r >= threshold) out[count++] = (Item){p->m, p->r};
        }
    }
    for (; i < s->n; ++i) {
        const Rating *p = &s->rows[i];
        if (p->u == u && p->r >= threshold) out[count++] = (Item){p->m, p->r};
    }
    return count;
}

static int hash_filter(const Store *s, int u, int threshold, Item *out) {
    int count = 0;
    int i = 0;
    for (; i + 3 < s->n; i += 4) {
        const Node *nodes = s->pool + i;
        if (!any_user(u, nodes[0].row.u, nodes[1].row.u, nodes[2].row.u, nodes[3].row.u)) continue;
        for (int j = i; j < i + 4; ++j) {
            const Rating *p = &s->pool[j].row;
            if (p->u == u && p->r >= threshold) out[count++] = (Item){p->m, p->r};
        }
    }
    for (; i < s->n; ++i) {
        const Rating *p = &s->pool[i].row;
        if (p->u == u && p->r >= threshold) out[count++] = (Item){p->m, p->r};
    }
    return count;
}

static int sorted_filter(const Store *s, int u, int threshold, Item *out) {
    int count = 0;
    for (int i = lower_bound(s, u, 0); i < s->n && s->rows[i].u == u; ++i) {
        const Rating *p = &s->rows[i];
        if (p->r >= threshold) out[count++] = (Item){p->m, p->r};
    }
    return count;
}

static int indexed_filter(const Store *s, int u, int threshold, Item *out) {
    int count = 0;
    for (int i = s->offset[u]; i < s->offset[u + 1]; ++i) {
        const Rating *p = &s->pool[s->positions[i]].row;
        if (p->r >= threshold) out[count++] = (Item){p->m, p->r};
    }
    return count;
}

int store_filter(const Store *s, int u, int threshold, Item out[MOVIES]) {
    if (u < 1 || u > USERS || threshold < 1 || threshold > 5) return 0;
    switch (s->kind) {
        case ARRAY:   return array_filter(s, u, threshold, out);
        case HASH:    return hash_filter(s, u, threshold, out);
        case SORTED:  return sorted_filter(s, u, threshold, out);
        case INDEXED: return indexed_filter(s, u, threshold, out);
        default:      return 0;
    }
}

/* 小根堆优先淘汰低票影片。同票时先淘汰编号较大的影片。 */
static bool worse(Item a, Item b) {
    return a.score != b.score ? a.score < b.score : a.movie > b.movie;
}

static void sift_down(Item *heap, int n) {
    int i = 0;
    Item root = heap[0];
    while (2 * i + 1 < n) {
        int child = 2 * i + 1;
        if (child + 1 < n && worse(heap[child + 1], heap[child])) ++child;
        if (!worse(heap[child], root)) break;
        heap[i] = heap[child];
        i = child;
    }
    heap[i] = root;
}

int store_top(const Store *s, int u, int k, Item *out) {
    if (u < 1 || u > USERS || k < 1 || k > MOVIES) return 0;
    bool seen[MOVIES + 1] = {false};
    int totals[MOVIES + 1];
    const int *votes = s->votes;
    if (votes) {
        for (int i = s->offset[u]; i < s->offset[u + 1]; ++i)
            seen[s->pool[s->positions[i]].row.m] = true;
    } else {
        memset(totals, 0, sizeof totals);
        /* 普通结构仍然全量计票。按布局连续读取，直接累加 0 或 1。 */
        if (s->rows) {
            for (int i = 0; i < s->n; ++i) {
                const Rating *p = &s->rows[i];
                if (p->u == u) seen[p->m] = true;
                totals[p->m] += p->r >= HIGH;
            }
        } else {
            for (int i = 0; i < s->n; ++i) {
                const Rating *p = &s->pool[i].row;
                if (p->u == u) seen[p->m] = true;
                totals[p->m] += p->r >= HIGH;
            }
        }
        votes = totals;
    }
    /* 每组只保留最高票的原编号，同票时保留较小编号。任一编号已评则整组排除。 */
    int best[MOVIES + 1];
    if (s->entity) {
        for (int m = 1; m <= MOVIES; ++m) {
            int group = s->entity[m];
            if (group == m) best[group] = m;
            else {
                if (seen[m]) seen[group] = true;
                if (votes[m] > votes[best[group]]) best[group] = m;
            }
        }
    }
    /* 复用结果区作为容量为 K 的堆，结束时原地输出从优到劣的排名。 */
    int n = 0;
    for (int m = 1; m <= MOVIES; ++m) {
        if (s->entity) {
            int group = s->entity[m];
            if (seen[group] || best[group] != m) continue;
        } else if (seen[m]) continue;
        Item x = {m, votes[m]};
        if (n < k) {
            int i = n++;
            while (i && worse(x, out[(i - 1) / 2])) {
                out[i] = out[(i - 1) / 2];
                i = (i - 1) / 2;
            }
            out[i] = x;
        } else if (worse(out[0], x)) {
            out[0] = x;
            sift_down(out, n);
        }
    }
    for (int end = n - 1; end > 0; --end) {
        Item last = out[0];
        out[0] = out[end];
        out[end] = last;
        sift_down(out, end);
    }
    return n;
}
