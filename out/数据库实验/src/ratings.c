/* cc -std=c11 -O2 src/ratings.c src/stores.c -o ratings
   ratings --selftest | array | hash | sorted | indexed | --stage2 */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "stores.h"
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

enum { ROWS = 100000, FILTERS = 100, RANKINGS = 50, K = 10 };
static const char *const labels[] = {"array", "hash", "sorted", "indexed"};

static void require(bool ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "%s\n", message);
        exit(EXIT_FAILURE);
    }
}

static FILE *open_file(const char *path, const char *mode) {
    FILE *file = fopen(path, mode);
    if (!file) {
        perror(path);
        exit(EXIT_FAILURE);
    }
    return file;
}

static void finish(FILE *file) {
    int failed = ferror(file);
    int status = fclose(file);
    require(!failed && status == 0, "File I/O failed");
}

static bool number(char **p, int *value) {
    char *end;
    errno = 0;
    long x = strtol(*p, &end, 10);
    if (end == *p || errno == ERANGE || x < INT_MIN || x > INT_MAX) return false;
    *p = end;
    *value = (int)x;
    return true;
}

static bool parse_rating(char *line, Rating *x) {
    char *p = line;
    return number(&p, &x->u) && *p++ == ',' && number(&p, &x->m) && *p++ == ',' &&
           number(&p, &x->r) && *p++ == ',' && number(&p, &x->t) &&
           p[strspn(p, " \t\r\n")] == '\0' &&
           x->u >= 1 && x->u <= USERS && x->m >= 1 && x->m <= MOVIES &&
           x->r >= 1 && x->r <= 5 && x->t > 0;
}

/* 读取时检查联合键，避免重复评分破坏票数及每用户的最大记录数。 */
static int load(const char *path, Rating *rows) {
    FILE *file = open_file(path, "r");
    char line[256];
    require(fgets(line, sizeof line, file) != NULL, "Missing CSV header");
    line[strcspn(line, "\r\n")] = '\0';
    require(strcmp(line, "user_id,movie_id,rating,timestamp") == 0, "Invalid CSV header");
    unsigned char *seen = calloc((USERS * MOVIES + 7) / 8, 1);
    require(seen != NULL, "Cannot allocate key bitmap");
    int n = 0;
    while (fgets(line, sizeof line, file)) {
        Rating x;
        if (n == ROWS || (!strchr(line, '\n') && !feof(file)) || !parse_rating(line, &x)) {
            fprintf(stderr, "%s:%d Invalid CSV\n", path, n + 2);
            free(seen);
            fclose(file);
            return -1;
        }
        int key = (x.u - 1) * MOVIES + x.m - 1;
        unsigned char bit = (unsigned char)(1u << (key % 8));
        if (seen[key / 8] & bit) {
            fprintf(stderr, "%s:%d Duplicate rating (%d,%d)\n", path, n + 2, x.u, x.m);
            free(seen);
            fclose(file);
            return -1;
        }
        seen[key / 8] |= bit;
        rows[n++] = x;
    }
    free(seen);
    finish(file);
    return n;
}

/* prepare 从完整电影元数据生成映射，只有评分文件的通用 C11 样本沿用编号。 */
static int entities[MOVIES + 1];
static void load_entities(void) {
    FILE *file = fopen("data/aliases.csv", "r");
    if (!file && errno == ENOENT) return;
    require(file != NULL, "Cannot open movie aliases");
    char line[128];
    require(fgets(line, sizeof line, file) != NULL, "Missing movie alias header");
    line[strcspn(line, "\r\n")] = '\0';
    require(!strcmp(line, "movie_id,entity_id"), "Invalid movie alias header");
    for (int i = 1; i <= MOVIES; ++i) entities[i] = i;
    int last = 0;
    while (fgets(line, sizeof line, file)) {
        char *p = line;
        int id = 0, rep = 0;
        require((strchr(line, '\n') || feof(file)) &&
                number(&p, &id) && *p++ == ',' && number(&p, &rep) &&
                !p[strspn(p, " \t\r\n")] && last < id && id <= MOVIES &&
                rep >= 1 && rep < id && entities[rep] == rep, "Invalid movie alias");
        entities[id] = rep;
        last = id;
    }
    finish(file);
}

static void build(Store *s, Kind kind, const Rating *rows, int n) {
    require(store_init(s, kind, rows, n), "Cannot initialize store");
    if (entities[1]) s->entity = entities;
}

/* strtol 会把紧跟前一个数的 + 或 - 当作下一参数的符号。 */
static bool next_argument(char **p, int *value) {
    return (**p == ' ' || **p == '\t') && number(p, value);
}

static int console(Store *s) {
    puts("get U M / filter U MIN / set U M R / top U K / quit");
    char line[256];
    Item items[MOVIES];
    for (;;) {
        fputs("> ", stdout);
        fflush(stdout);
        if (!fgets(line, sizeof line, stdin)) break;
        if (!strchr(line, '\n') && !feof(stdin)) {
            int c;
            while ((c = getchar()) != EOF && c != '\n') {}
            puts("invalid");
            continue;
        }
        char *op = line + strspn(line, " \t\r\n");
        if (!*op) continue;
        char *p = op + strcspn(op, " \t\r\n");
        if (*p) *p++ = '\0';
        if (!strcmp(op, "quit")) {
            if (!p[strspn(p, " \t\r\n")]) break;
            puts("invalid");
            continue;
        }
        int u, m, r = 0;
        bool set = !strcmp(op, "set");
        if (!number(&p, &u) || !next_argument(&p, &m) || (set && !next_argument(&p, &r)) ||
            p[strspn(p, " \t\r\n")] || u < 1 || u > USERS) {
            puts("invalid");
            continue;
        }
        if ((set || !strcmp(op, "get")) && (m < 1 || m > MOVIES)) {
            puts("invalid");
        } else if (!strcmp(op, "get")) {
            printf("%d (0 = missing)\n", store_get(s, u, m));
        } else if (set) {
            puts(store_update(s, u, m, r) ? "ok" : "invalid or missing");
        } else {
            int count;
            if (!strcmp(op, "filter") && m >= 1 && m <= 5)
                count = store_filter(s, u, m, items);
            else if (!strcmp(op, "top") && m > 0 && m <= MOVIES)
                count = store_top(s, u, m, items);
            else {
                puts("invalid");
                continue;
            }
            for (int i = 0; i < count; ++i) printf("%d:%d ", items[i].movie, items[i].score);
            putchar('\n');
        }
    }
    return ferror(stdin) || ferror(stdout) ? EXIT_FAILURE : EXIT_SUCCESS;
}

/* 固定 32 位 MT19937 和前向 Fisher-Yates。按位拒绝采样，
   复现本项目原 libc++ 批次的顺序，不依赖平台 rand() 或 C++ 库。 */
typedef struct { uint32_t words[624]; int next; } Random;
static void seed(Random *g, uint32_t first) {
    g->words[0] = first;
    for (uint32_t i = 1; i < 624; ++i) {
        uint32_t x = g->words[i - 1];
        g->words[i] = UINT32_C(1812433253) * (x ^ (x >> 30)) + i;
    }
    g->next = 624;
}

static uint32_t draw(Random *g) {
    if (g->next == 624) {
        for (int i = 0; i < 624; ++i) {
            uint32_t x = (g->words[i] & 0x80000000u) | (g->words[(i + 1) % 624] & 0x7fffffffu);
            g->words[i] = g->words[(i + 397) % 624] ^ (x >> 1) ^ ((x & 1u) ? 0x9908b0dfu : 0u);
        }
        g->next = 0;
    }
    uint32_t y = g->words[g->next++];
    y ^= y >> 11;
    y ^= (y << 7) & 0x9d2c5680u;
    y ^= (y << 15) & 0xefc60000u;
    return y ^ (y >> 18);
}

static void shuffle(Rating *v, int n, Random *g) {
    for (int i = 0; i < n - 1; ++i) {
        uint32_t max = (uint32_t)(n - i - 1);
        uint32_t mask = 1;
        while (mask < max) mask = (mask << 1) | 1u;
        uint32_t delta;
        do { delta = draw(g) & mask; } while (delta > max);
        int j = i + (int)delta;
        Rating x = v[i];
        v[i] = v[j];
        v[j] = x;
    }
}

typedef struct {
    Rating *keys, *edits;
    int users[FILTERS], count, crossings;
} Work;

static Work workload(const Rating *v, int n, Random *g, int count) {
    Work w = {.count = count};
    w.keys = calloc((size_t)count, sizeof *w.keys);
    w.edits = calloc((size_t)count, sizeof *w.edits);
    require(w.keys && w.edits, "Cannot allocate workload");
    Store state;
    build(&state, HASH, v, n);
    int degree[USERS + 1] = {0}, eligible[USERS], size = 0;
    for (int i = 0; i < n; ++i) ++degree[v[i].u];
    for (int u = 1; u <= USERS; ++u)
        if (degree[u] && degree[u] < MOVIES) eligible[size++] = u;
    require(size > 0, "No eligible user for missing queries");
    for (int i = 0; i < count; ++i) {
        Rating key = v[draw(g) % (unsigned)n];
        /* 偶数位置命中，奇数位置查缺失的评分。 */
        if (i % 2) {
            if (degree[key.u] >= MOVIES) key.u = eligible[draw(g) % (unsigned)size];
            for (int t = 0; t < 32 && store_get(&state, key.u, key.m); ++t)
                key.m = 1 + (int)(draw(g) % MOVIES);
            if (store_get(&state, key.u, key.m)) {
                key.m = 1;
                while (key.m <= MOVIES && store_get(&state, key.u, key.m)) ++key.m;
                require(key.m <= MOVIES, "Cannot construct missing key");
            }
        }
        w.keys[i] = key;
        Rating *e = &state.pool[draw(g) % (unsigned)n].row;
        int next = e->r % 5 + 1;
        w.crossings += (e->r >= HIGH) != (next >= HIGH);
        e->r = next;
        w.edits[i] = *e;
    }
    for (int i = 0; i < FILTERS; ++i) w.users[i] = v[draw(g) % (unsigned)n].u;
    store_free(&state);
    return w;
}

static void build_all(Store *s, const Rating *v, int n) {
    for (int j = 0; j < STORE_COUNT; ++j) build(&s[j], (Kind)j, v, n);
}
static void free_all(Store *s) {
    for (int j = 0; j < STORE_COUNT; ++j) store_free(&s[j]);
}

static int compare_movie(const void *a, const void *b) {
    return ((const Item *)a)->movie - ((const Item *)b)->movie;
}
static void equal_items(const Item *a, int na, const Item *b, int nb) {
    require(na == nb, "List lengths differ");
    for (int i = 0; i < na; ++i)
        require(a[i].movie == b[i].movie && a[i].score == b[i].score, "Movie or score differs");
}
static void check_user(const Store *s, int u) {
    Item ref[MOVIES], got[MOVIES], top[K], actual[K];
    int n = store_filter(&s[ARRAY], u, HIGH, ref);
    qsort(ref, (size_t)n, sizeof *ref, compare_movie);
    int k = store_top(&s[ARRAY], u, K, top);
    for (int j = 1; j < STORE_COUNT; ++j) {
        int size = store_filter(&s[j], u, HIGH, got);
        qsort(got, (size_t)size, sizeof *got, compare_movie);
        equal_items(ref, n, got, size);
        int count = store_top(&s[j], u, K, actual);
        equal_items(top, k, actual, count);
    }
}
static void check_votes(const Store *s) {
    int votes[MOVIES + 1] = {0};
    for (int i = 0; i < s[ARRAY].n; ++i) {
        const Rating *p = &s[ARRAY].rows[i];
        votes[p->m] += p->r >= HIGH;
    }
    for (int m = 1; m <= MOVIES; ++m)
        require(votes[m] == s[INDEXED].votes[m], "Vote count differs");
}

static void selftest(void) {
    Random g;
    seed(&g, 42);
    require(draw(&g) == 1608637542u && draw(&g) == 3421126067u, "Unexpected random sequence");
    Rating sample[] = {{1,1,5,1}, {2,2,4,1}, {2,3,5,1}, {3,3,4,1}};
    Store s[STORE_COUNT];
    build_all(s, sample, 4);
    Item expected[] = {{3,2}, {2,1}}, got[MOVIES];
    for (int j = 0; j < STORE_COUNT; ++j) {
        int n = store_top(&s[j], 1, 2, got);
        equal_items(expected, 2, got, n);
        require(store_filter(&s[j], 1, 5, got) == 1 && !store_get(&s[j], 1, 2), "Bad lookup");
        require(!store_update(&s[j], 1, 1, 7) && !store_update(&s[j], 1, 2, 5), "Invalid edit");
        require(store_update(&s[j], 3, 3, 1) && store_top(&s[j], 1, 1, got) == 1 &&
                got[0].movie == 2, "Bad tie break");
    }
    const int changes[] = {3,4,3,4,5,5,4,4,0,6};
    for (size_t i = 0; i < sizeof changes / sizeof *changes; ++i) {
        int r = changes[i];
        for (int j = 0; j < STORE_COUNT; ++j)
            require(store_update(&s[j], 2, 2, r) == (r >= 1 && r <= 5), "Bad update");
        check_votes(s);
        for (int u = 1; u <= 4; ++u) check_user(s, u);
    }
    free_all(s);
    puts("selftest PASS");
}

static void verify(const Rating *v, int n, const Work *w) {
    Store s[STORE_COUNT];
    build_all(s, v, n);
    for (int i = 0; i < w->count && i < 1000; ++i) {
        Rating x = w->keys[i];
        for (int j = 0; j < STORE_COUNT; ++j)
            require(store_get(&s[j], x.u, x.m) == (i % 2 ? 0 : x.r), "Lookup differs");
    }
    int crossings = 0;
    for (int i = 0; i < w->count; ++i) {
        Rating e = w->edits[i];
        int old = store_get(&s[HASH], e.u, e.m);
        require(old != e.r && old != 0, "Invalid generated edit");
        crossings += (old >= HIGH) != (e.r >= HIGH);
        for (int j = 0; j < STORE_COUNT; ++j)
            require(store_update(&s[j], e.u, e.m, e.r), "Edit failed");
    }
    require(crossings == w->crossings, "Crossing count differs");
    check_votes(s);
    for (int i = 0; i < FILTERS; ++i) check_user(s, w->users[i]);
    free_all(s);
}

/* 使用单调时钟，返回毫秒。 */
static double now_ms(void) {
#ifdef _WIN32
    LARGE_INTEGER count, frequency;
    require(QueryPerformanceFrequency(&frequency) && QueryPerformanceCounter(&count), "Clock failed");
    return 1000.0 * (double)count.QuadPart / (double)frequency.QuadPart;
#else
    struct timespec ts;
    require(clock_gettime(CLOCK_MONOTONIC, &ts) == 0, "Clock failed");
    return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1e6;
#endif
}

static void hash_stats(FILE *out, const Store *s) {
    if (!s->head) {
        fputs(",,,,,", out);
        return;
    }
    int occupied = 0, longest = 0;
    double probes = 0;
    for (int i = 0; i < s->buckets; ++i) {
        int len = 0;
        for (int p = s->head[i]; p != -1; p = s->pool[p].next) ++len;
        occupied += len > 0;
        if (len > longest) longest = len;
        probes += 0.5 * len * (len + 1);
    }
    fprintf(out, "%d,%d,%d,%d,%.6f,%.6f", s->buckets, occupied, s->n - occupied,
            longest, (double)s->n / s->buckets, probes / s->n);
}

typedef enum { BASELINE, INDEPENDENT, MIXED } Mode;

static double edit_batch(Store *s, const Work *w, int from, int to, long long *sum) {
    double start = now_ms();
    for (int i = from; i < to; ++i) {
        Rating e = w->edits[i];
        *sum += store_update(s, e.u, e.m, e.r);
    }
    return now_ms() - start;
}

static long long benchmark(const Rating *v, int n, const Work *w, Kind kind,
                           int trial, Mode mode, FILE *out) {
    Store s;
    double start = now_ms();
    build(&s, kind, v, n);
    double build_ms = now_ms() - start;
    double lookup = 0, filter = 0, edit = 0, rank = 0;
    long long sum = 0;
    int chunks = mode == MIXED ? 50 : 1;
    Item items[MOVIES];
    for (int block = 0; block < chunks; ++block) {
        int from = w->count * block / chunks, to = w->count * (block + 1) / chunks;
        start = now_ms();
        for (int i = from; i < to; ++i) {
            Rating key = w->keys[i];
            sum += store_get(&s, key.u, key.m);
        }
        lookup += now_ms() - start;
        start = now_ms();
        for (int i = FILTERS * block / chunks; i < FILTERS * (block + 1) / chunks; ++i) {
            int len = store_filter(&s, w->users[i], HIGH, items);
            if (mode == BASELINE) sum += len;
            else for (int j = 0; j < len; ++j) sum += items[j].movie * 7 + items[j].score;
        }
        filter += now_ms() - start;
        /* 基线先改分再排行。第二阶段的独立负载将全部只读操作放在改分之前。 */
        if (mode != INDEPENDENT) edit += edit_batch(&s, w, from, to, &sum);
        start = now_ms();
        for (int i = RANKINGS * block / chunks; i < RANKINGS * (block + 1) / chunks; ++i) {
            int len = store_top(&s, w->users[i], K, items);
            for (int j = 0; j < len; ++j) {
                if (mode == BASELINE) sum += items[j].movie + items[j].score;
                else sum += (j + 1) * (items[j].movie * 1000 + items[j].score);
            }
        }
        rank += now_ms() - start;
        if (mode == INDEPENDENT) edit += edit_batch(&s, w, from, to, &sum);
    }
    if (mode != BASELINE) {
        for (int i = 0; i < n; ++i) {
            const Rating *x = store_at(&s, i);
            sum += (x->u * 2000LL + x->m) * x->r;
        }
    }
    /* 第 0 轮只预热，校验和仍需参与比较。 */
    if (trial > 0) {
        fprintf(out, "%d,%s,%d,", n, labels[kind], trial);
        if (mode != BASELINE)
            fprintf(out, "%s,%.6f,", mode == MIXED ? "mixed" : "independent", build_ms);
        fprintf(out, "%.6f,%.6f,%.6f,%.6f,%zu,%lld", lookup, filter, edit, rank, store_bytes(&s), sum);
        if (mode != BASELINE) {
            fprintf(out, ",%d,%d,%d,%d,%d,", w->count, FILTERS, w->count, RANKINGS, w->crossings);
            hash_stats(out, &s);
        }
        fputc('\n', out);
    }
    store_free(&s);
    return sum;
}

/* 直接运行也只在全部校验通过后发布。暂存文件与各自的目标在同一目录。 */
typedef struct {
    const char *path;
    char temp[512];
    FILE *stream;
} Output;

static Output timing, ranking;

static void discard(Output *out) {
    if (out->stream) fclose(out->stream);
    if (out->temp[0]) remove(out->temp);
}

static void cleanup(void) {
    discard(&timing);
    discard(&ranking);
}

static void stage(Output *out, const char *dir, const char *path) {
    out->path = path;
#ifdef _WIN32
    bool exists = GetFileAttributesA(path) != INVALID_FILE_ATTRIBUTES;
#else
    struct stat st;
    bool exists = lstat(path, &st) == 0;
#endif
    if (exists) {
        fprintf(stderr, "Refusing to overwrite %s\n", path);
        exit(EXIT_FAILURE);
    }
#ifdef _WIN32
    char name[MAX_PATH];
    require(GetTempFileNameA(dir, "t1r", 0, name) != 0, "Cannot stage output");
    strcpy(out->temp, name);
    out->stream = open_file(out->temp, "w");
#else
    char name[sizeof out->temp];
    snprintf(name, sizeof name, "%s/.ratings-XXXXXX", dir);
    int fd = mkstemp(name);
    require(fd >= 0, "Cannot stage output");
    strcpy(out->temp, name);
    out->stream = fdopen(fd, "w");
    if (!out->stream) close(fd);
    require(out->stream != NULL, "Cannot open staged output");
#endif
}

static void seal(Output *out) {
    FILE *file = out->stream;
    out->stream = NULL;
    finish(file);
}

/* 目标若在计时期间出现，仍不允许替换。普通 rename 在 POSIX 会覆盖目标。 */
static bool publish(Output *out) {
#ifdef _WIN32
    if (MoveFileA(out->temp, out->path)) {
        out->temp[0] = '\0';
        return true;
    }
#else
    if (link(out->temp, out->path) == 0) return true;
#endif
    fprintf(stderr, "Cannot publish %s without overwriting existing files\n", out->path);
    return false;
}

static void run_benchmarks(Rating *v, bool stage2, FILE *out) {
    Random g;
    seed(&g, 42);
    shuffle(v, ROWS, &g);
    if (stage2)
        fputs("n,store,trial,workload,build_ms,lookup_ms,filter_ms,update_ms,top_ms,bytes,checksum,"
              "lookup_count,filter_count,update_count,top_count,crossings,buckets,occupied,"
              "collisions,max_chain,load_factor,mean_probes\n", out);
    else fputs("n,store,trial,lookup_ms,filter_ms,update_ms,top_ms,bytes,checksum\n", out);
    const int sizes[] = {10000, 50000, ROWS};
    for (size_t i = 0; i < sizeof sizes / sizeof *sizes; ++i) {
        int n = sizes[i];
        Work w = workload(v, n, &g, stage2 ? 50000 : 1000);
        verify(v, n, &w);
        long long reference[] = {-1, -1, -1};
        for (int trial = stage2 ? 0 : 1; trial <= (stage2 ? 10 : 5); ++trial) {
            for (int pass = 0; pass < (stage2 ? 2 : 1); ++pass) {
                Mode mode = stage2 ? ((pass + trial) % 2 ? MIXED : INDEPENDENT) : BASELINE;
                for (int j = 0; j < (stage2 ? STORE_COUNT : 2); ++j) {
                    Kind kind = stage2 ? (Kind)((j + trial + pass) % STORE_COUNT)
                                       : (Kind)((j + trial + 1) % 2);
                    long long sum = benchmark(v, n, &w, kind, trial, mode, out);
                    if (reference[mode] < 0) reference[mode] = sum;
                    require(sum == reference[mode], "Benchmark checksum differs");
                }
            }
            require(fflush(out) == 0 && !ferror(out), "Benchmark write failed");
        }
        free(w.keys);
        free(w.edits);
        printf("%d verified%s\n", n, stage2 ? ", 10 measured rounds" : "");
        fflush(stdout);
    }
}

static void rankings(const Rating *v, int n, FILE *file) {
    Store stores[STORE_COUNT];
    build_all(stores, v, n);
    fputs("user_id,movies\n", file);
    for (int u = 1; u <= USERS; ++u) {
        Item ref[K], actual[K];
        int count = store_top(&stores[ARRAY], u, K, ref);
        for (int j = 1; j < STORE_COUNT; ++j) {
            int len = store_top(&stores[j], u, K, actual);
            equal_items(ref, count, actual, len);
        }
        fprintf(file, "%d,", u);
        for (int i = 0; i < count; ++i) fprintf(file, "%d ", ref[i].movie);
        fputc('\n', file);
    }
    free_all(stores);
    puts("943 rankings verified");
}

int main(int argc, char **argv) {
    require(argc <= 2, "Expected a single mode");
    if (argc == 2 && !strcmp(argv[1], "--selftest")) {
        selftest();
        return EXIT_SUCCESS;
    }
    bool stage2 = argc == 2 && !strcmp(argv[1], "--stage2");
    Rating *rows = calloc(ROWS, sizeof *rows);
    require(rows != NULL, "Cannot allocate input");
    int n = load("data/ratings.csv", rows);
    load_entities();
    int status = EXIT_FAILURE;
    if (n <= 0) {
        fputs("No valid input ratings\n", stderr);
    } else if (argc == 2 && !stage2) {
        int j = 0;
        while (j < STORE_COUNT && strcmp(argv[1], labels[j])) ++j;
        if (j == STORE_COUNT) fputs("Expected array, hash, sorted, indexed or --stage2\n", stderr);
        else {
            Store s;
            build(&s, (Kind)j, rows, n);
            status = console(&s);
            store_free(&s);
        }
    } else if (n != ROWS) {
        fputs("Expected 100000 input ratings\n", stderr);
    } else {
        Rating *base = calloc(ROWS, sizeof *base);
        require(base != NULL, "Cannot allocate training input");
        n = load("data/base.csv", base);
        if (n == 90570) {
            require(atexit(cleanup) == 0, "Cannot register output cleanup");
            stage(&timing, "results", stage2 ? "results/bench_stage2.csv" : "results/bench.csv");
            stage(&ranking, "data", "data/c_top.csv");
            rankings(base, n, ranking.stream);
            free(base);
            seal(&ranking);
            run_benchmarks(rows, stage2, timing.stream);
            seal(&timing);
            if (publish(&timing)) {
                if (publish(&ranking)) status = EXIT_SUCCESS;
                else if (remove(timing.path) != 0) perror(timing.path);
            }
        } else {
            free(base);
            fputs("Expected 90570 training ratings\n", stderr);
        }
    }
    free(rows);
    return status;
}
