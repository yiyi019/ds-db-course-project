#ifndef T1_SELECTION_H
#define T1_SELECTION_H
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

/* Unsorted candidates have unique movie IDs. One total ordering for all paths. */
typedef struct { int id, votes; } Pick;

static inline double milliseconds(void) {
    struct timespec ts;
    timespec_get(&ts, TIME_UTC);
    return ts.tv_sec * 1000.0 + ts.tv_nsec * 1e-6;
}
static inline void *allocate(size_t count, size_t width) {
    if (count > SIZE_MAX/width) exit(2);
    void *p=calloc(count ? count : 1,width);
    if (!p) { fprintf(stderr,"allocation failed\n"); exit(2); }
    return p;
}
static inline int better(Pick x, Pick y) {
    return x.votes==y.votes ? x.id<y.id : x.votes>y.votes;
}
static inline int compare_pick(const void *a, const void *b) {
    Pick x=*(const Pick *)a, y=*(const Pick *)b;
    return better(y,x)-better(x,y);
}
static inline void swap_pick(Pick *a,Pick *b) { Pick t=*a; *a=*b; *b=t; }
static inline void sink(Pick *a,int n) {
    for (int i=0; 2*i+1<n;) {
        int j=2*i+1;
        if (j+1<n && better(a[j],a[j+1])) j++;
        if (!better(a[i],a[j])) break;
        swap_pick(&a[i],&a[j]);
        i=j;
    }
}
static inline void offer(Pick *a,int *count,int k,Pick x) {
    if (k<=0) return;
    if (*count<k) {
        int i=(*count)++;
        while (i && better(a[(i-1)/2],x)) {
            a[i]=a[(i-1)/2];
            i=(i-1)/2;
        }
        a[i]=x;
    } else if (better(x,a[0])) {
        a[0]=x;
        sink(a,k);
    }
}
static inline void finish_heap(Pick *heap,int n) {
    for (int end=n-1; end>0; --end) {
        swap_pick(heap,heap+end);
        sink(heap,end);
    }
}
static inline uint64_t checksum(Pick *a,int n) {
    uint64_t v=0;
    for (int i=0;i<n;i++) v=v*1000003ULL+a[i].id*31ULL+a[i].votes;
    return v;
}
#endif
