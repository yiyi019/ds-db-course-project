#ifndef DYNAMIC_STORE_H
#define DYNAMIC_STORE_H
#include "../topk_c/selection.h"
#include <limits.h>

/* Hash slots keep stable positions until compaction. Deleted keys leave the
 * bucket chain immediately. A stale CSR position is ignored when rating == 0. */
typedef struct { int u,m,r; } Row;
typedef enum { ARRAY, SORTED, HASH, EAGER, BATCH, DELTA } Kind;
typedef struct {
    Row *a;
    Kind kind;
    int users,movies,size,used,cap,buckets;
    int *head,*next,*offset,*pos,*votes;
    int base,dirty,rebuilds;
    size_t bytes,peak;
    double maintenance;
} Store;
static int cmp(const void *a,const void *b) {
    const Row *x=a,*y=b;
    return x->u==y->u ? x->m-y->m : x->u-y->u;
}
static int bucket(Store *s,int u,int m) {
    return ((uint32_t)u*2654435761u ^ (uint32_t)m*2246822519u)%s->buckets;
}
static int lower(Store *s,Row x) {
    int l=0,h=s->used;
    while(l<h) {
        int mid=l+(h-l)/2;
        if(cmp(&s->a[mid],&x)<0) l=mid+1;
        else h=mid;
    }
    return l;
}
static int locate(Store *s,int u,int m,int *probes) {
    if(s->kind==SORTED) {
        int l=0,h=s->used;
        while(l<h) {
            int mid=l+(h-l)/2;
            int c=cmp(&s->a[mid],&(Row){u,m,0});
            ++*probes;
            if(!c) return mid;
            if(c<0) l=mid+1; else h=mid;
        }
    } else if(s->kind==ARRAY) {
        for(int i=0;i<s->used;i++) {
            ++*probes;
            if(s->a[i].u==u && s->a[i].m==m) return i;
        }
    } else {
        for(int i=s->head[bucket(s,u,m)];i!=-1;i=s->next[i]) {
            ++*probes;
            if(s->a[i].u==u && s->a[i].m==m) return i;
        }
    }
    return -1;
}
static void link_row(Store *s,int i) {
    int b=bucket(s,s->a[i].u,s->a[i].m);
    s->next[i]=s->head[b];
    s->head[b]=i;
}
static void reindex(Store *s) {
    /* Use offsets as fill cursors and shift back afterwards. */
    memset(s->offset,0,(s->users+2)*sizeof(int));
    for(int i=0;i<s->used;i++) if(s->a[i].r) s->offset[s->a[i].u+1]++;
    for(int u=1;u<=s->users;u++) s->offset[u+1]+=s->offset[u];
    for(int i=0;i<s->used;i++) if(s->a[i].r) s->pos[s->offset[s->a[i].u]++]=i;
    for(int u=s->users;u>0;u--) s->offset[u+1]=s->offset[u];
    s->offset[1]=0;
    s->base=s->used;
    s->dirty=0;
    s->rebuilds++;
}
static void release(Store *s) {
    free(s->a); free(s->head); free(s->next); free(s->pos); free(s->offset); free(s->votes);
    *s=(Store){0};
}
static int init(Store *s,Kind kind,Row *rows,int n,int users,int movies,int cap) {
    if(cap<n || n<0 || cap<=0 || cap>INT_MAX/3 || users<1 || movies<1 ||
       users>INT_MAX-2 || movies>INT_MAX-2 || (size_t)cap>SIZE_MAX/sizeof(Row)) return 0;
    *s=(Store){.users=users,.movies=movies,.kind=kind,.cap=cap,.size=n,.used=n};
    s->a=malloc((size_t)cap*sizeof(Row));
    if(!s->a) return 0;
    s->bytes=(size_t)cap*sizeof(Row);
    if(n) memcpy(s->a,rows,(size_t)n*sizeof(Row));
    if(kind==SORTED) qsort(s->a,n,sizeof(Row),cmp);
    if(kind>=HASH) {
        s->buckets=cap+cap/3+1;
        s->head=malloc(s->buckets*sizeof(int));
        s->next=malloc(cap*sizeof(int));
        if(!s->head || !s->next) goto fail;
        s->bytes+=((size_t)cap+s->buckets)*sizeof(int);
        for(int i=0;i<s->buckets;i++) s->head[i]=-1;
        for(int i=0;i<n;i++) link_row(s,i);
    }
    if(kind>=EAGER) {
        s->offset=calloc(users+2,sizeof(int));
        s->pos=malloc(cap*sizeof(int));
        s->votes=calloc(movies+1,sizeof(int));
        if(!s->offset || !s->pos || !s->votes) goto fail;
        s->bytes+=((size_t)users+movies+3+cap)*sizeof(int);
        for(int i=0;i<n;i++) s->votes[rows[i].m]+=rows[i].r>=4;
        reindex(s);
        s->rebuilds=0;
    }
    s->peak=s->bytes;
    return 1;
fail:
    release(s);
    return 0;
}
static int grow(Store *s) {
    if(s->cap>INT_MAX/6) return 0;
    Row *live=malloc((size_t)s->size*sizeof(Row));
    if(!live && s->size) return 0;
    int n=0;
    for(int i=0;i<s->used;i++) if(s->a[i].r) live[n++]=s->a[i];
    Store tmp;
    int ok=init(&tmp,s->kind,live,n,s->users,s->movies,2*s->cap);
    free(live);
    if(!ok) return 0;
    size_t peak=s->bytes+tmp.bytes+n*sizeof(Row);
    tmp.peak=s->peak>peak ? s->peak : peak;
    tmp.rebuilds=s->rebuilds+1;
    tmp.maintenance=s->maintenance;
    release(s);
    *s=tmp;
    return 1;
}
static void maintain(Store *s,int index,int delta) {
    int u=s->a[index].u;
    if(s->kind==EAGER) {
        int p=s->offset[u+1];
        if(delta<0) {
            p=s->offset[u];
            while(p<s->offset[u+1] && s->pos[p]!=index) p++;
            if(p==s->offset[u+1]) exit(3);
            memmove(s->pos+p,s->pos+p+1,(s->size-p)*sizeof(int));
        } else {
            memmove(s->pos+p+1,s->pos+p,(s->size-1-p)*sizeof(int));
            s->pos[p]=index;
        }
        for(int j=u+1;j<=s->users+1;j++) s->offset[j]+=delta;
        s->base=s->used;
    } else if(s->kind==BATCH && ++s->dirty>=8) reindex(s);
}

/* 0 rejected, 1 committed, -1 allocation failed without changing the store. */
static int mutate(Store *s,int op,Row x) {
    if(x.u<1 || x.u>s->users || x.m<1 || x.m>s->movies ||
       (op!='D' && (x.r<1 || x.r>5))) return 0;
    int probes=0,i=locate(s,x.u,x.m,&probes);
    if((op=='I')!=(i<0)) return 0;
    if(op=='U') {
        if(s->votes) s->votes[x.m]+=(x.r>=4)-(s->a[i].r>=4);
        s->a[i].r=x.r;
        return 1;
    }
    if(op=='I') {
        if(s->used==s->cap && !grow(s)) return -1;
        i=s->used;
        if(s->kind==SORTED) {
            i=lower(s,x);
            memmove(s->a+i+1,s->a+i,(s->used-i)*sizeof(Row));
        }
        s->a[i]=x;
        if(s->head) link_row(s,i);
        ++s->used; ++s->size;
        if(s->votes) s->votes[x.m]+=x.r>=4;
    } else if(op=='D') {
        --s->size;
        if(s->kind==ARRAY) s->a[i]=s->a[--s->used];
        else if(s->kind==SORTED) {
            --s->used;
            memmove(s->a+i,s->a+i+1,(s->used-i)*sizeof(Row));
        } else {
            int *p=&s->head[bucket(s,x.u,x.m)];
            while(*p!=i) p=&s->next[*p];
            *p=s->next[i];
            if(s->votes) s->votes[x.m]-=s->a[i].r>=4;
            s->a[i].r=0;
        }
    } else return 0;
    if(s->votes) {
        double t=milliseconds();
        maintain(s,i,op=='I'?1:-1);
        s->maintenance+=milliseconds()-t;
    }
    return 1;
}

static uint64_t history(Store *s,int u,int threshold,int *seen,int *entity,int *probes) {
    int start=0,end=s->used;
    if(s->offset) {
        start=s->offset[u]; end=s->offset[u+1];
    } else if(s->kind==SORTED) {
        start=lower(s,(Row){u,0,0}); end=lower(s,(Row){u+1,0,0});
    }
    uint64_t sum=0;
    for(int pass=0;pass<(s->offset ? 2 : 1);pass++) {
        if(pass) {start=s->base;end=s->used;}
        *probes+=end-start;
        for(int j=start;j<end;j++) {
            Row r=s->a[s->offset && !pass ? s->pos[j] : j];
            if(r.u!=u || r.r<threshold) continue;
            if(seen) seen[entity[r.m]]=1;
            sum+=(uint64_t)r.m*7+r.r;
        }
    }
    return sum;
}
static uint64_t popular(Store *s,int u,int *entity,int *work,int *probes) {
    int n=s->movies,count=0;
    int *seen=work,*best=work+n+1,*v=s->votes;
    memset(work,0,2*(n+1)*sizeof(int));
    if(!v) {
        v=best+n+1;
        memset(v,0,(n+1)*sizeof(int));
        *probes+=s->used;
        for(int i=0;i<s->used;i++) {
            Row x=s->a[i];
            v[x.m]+=x.r>=4;
            if(x.u==u && x.r) seen[entity[x.m]]=1;
        }
    } else history(s,u,1,seen,entity,probes);
    Pick a[10];
    for(int m=1;m<=n;m++) {
        int g=entity[m];
        if(!best[g] || v[m]>v[best[g]]) best[g]=m;
    }
    for(int m=1;m<=n;m++) if(!seen[entity[m]] && best[entity[m]]==m)
        offer(a,&count,10,(Pick){m,v[m]});
    finish_heap(a,count);
    return checksum(a,count);
}
#endif
