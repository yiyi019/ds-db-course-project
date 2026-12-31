#include "../topk_c/selection.h"
typedef struct { int entity,year,mask; } Movie;
typedef struct { int u,m,r; } Rating;
typedef struct { int user,year,mask,minimum,k; } Query;

enum { MAX_ID=1682, MAX_USERS=943, MAX_K=20 };
static Movie films[MAX_ID+1];
static int ids[MAX_ID], totals[MAX_ID+1], votes[MAX_ID+1], nm;
static unsigned char history[MAX_USERS+1][MAX_ID+1];
static Pick order[MAX_ID];
static Rating *rows;
static int n;

static void aggregate(int *count,int *score) {
    for(int i=0;i<n;i++) {
        if(!rows[i].r) continue;
        int m=rows[i].m;
        ++count[m];
        score[m]+=rows[i].r>=4;
    }
}
static void sort_popular(void) {
    for(int i=0;i<nm;i++) order[i]=(Pick){ids[i],votes[ids[i]]};
    qsort(order,nm,sizeof(Pick),compare_pick);
}
static int eligible(Query q,int m,const int *count) {
    Movie item=films[m];
    return !history[q.user][item.entity] && count[m]>=q.minimum &&
        (!q.year || item.year>=q.year) && (!q.mask || (item.mask&q.mask));
}
static int query(Query q,int mode,Pick *out,int *inspected) {
    int cnt=0;
    *inspected=0;
    if(mode==2) {
        unsigned char done[MAX_ID+1]={0};
        for(int i=0;i<nm && cnt<q.k;i++) {
            int m=order[i].id,g=films[m].entity;
            ++*inspected;
            if(!done[g] && eligible(q,m,totals)) {
                out[cnt++]=order[i]; done[g]=1;
            }
        }
        return cnt;
    }
    int temp[MAX_ID+1]={0},popular[MAX_ID+1]={0},best[MAX_ID+1]={0};
    const int *count=totals,*score=votes;
    if(mode==0) {
        aggregate(temp,popular);
        count=temp; score=popular;
    }
    for(int i=0;i<nm;i++) {
        int m=ids[i],g=films[m].entity,b=best[g];
        ++*inspected;
        if(eligible(q,m,count) && (!b || better((Pick){m,score[m]},(Pick){b,score[b]}))) best[g]=m;
    }
    for(int i=0;i<nm;i++) {
        int m=ids[i];
        if(best[films[m].entity]==m) offer(out,&cnt,q.k,(Pick){m,score[m]});
    }
    finish_heap(out,cnt);
    return cnt;
}
int main(void) {
    int cases,trials,edit;
    if(scanf("%d%d%d%d%d",&nm,&n,&cases,&trials,&edit)!=5 || nm<1 || nm>MAX_ID ||
        n<1 || n>100000 || cases<1 || edit<0 || edit>=n) return 2;
    for(int i=0;i<nm;i++) {
        int m;
        Movie row;
        if(scanf("%d%d%d%d",&m,&row.entity,&row.year,&row.mask)!=4 || m<1 || m>MAX_ID ||
            row.entity<1 || row.entity>MAX_ID || films[m].entity) return 2;
        ids[i]=m; films[m]=row;
    }
    rows=allocate(n,sizeof(Rating));
    for(int i=0;i<n;i++) {
        Rating *r=rows+i;
        if(scanf("%d%d%d",&r->u,&r->m,&r->r)!=3 || r->u<1 || r->u>MAX_USERS ||
           r->m<1 || r->m>MAX_ID || !films[r->m].entity) return 2;
        history[r->u][films[r->m].entity]=1;
    }
    double t=milliseconds();
    aggregate(totals,votes);
    double summed=milliseconds();
    sort_popular();
    double sorted=milliseconds();
    printf("init,%.6f,%.6f\n",summed-t,sorted-summed);
    for(int i=0;i<cases;i++) {
        Query q;
        int change;
        if(scanf("%d%d%d%d%d%d",&q.user,&q.year,&q.mask,&q.minimum,&q.k,&change)!=6 ||
           q.user<1 || q.user>MAX_USERS || q.k<1 || q.k>MAX_K) return 2;
        if(change) {
            if(change != 5 && change != -1) return 2;
            t=milliseconds();
            Rating *r=rows+edit;
            votes[r->m]+=(change>=4)-(r->r>=4);
            if(change<0) {
                --totals[r->m]; r->r=0;
                int e=films[r->m].entity;
                history[r->u][e]=0;
                for(int j=0;j<n;j++) if(rows[j].r && rows[j].u==r->u && films[rows[j].m].entity==e)
                    history[r->u][e]=1;
            } else r->r=change;
            summed=milliseconds();
            sort_popular();
            printf("%s,%.6f,%.6f\n",change<0?"delete":"edit",summed-t,milliseconds()-summed);
        }
        for(int trial=0;trial<=trials;trial++) for(int j=0;j<3;j++) {
            int mode=(trial+j)%3,inspected=0,sz=0;
            Pick out[MAX_K];
            uint64_t digest=0;
            int reps=mode==0?5:100;
            t=milliseconds();
            for(int rep=0;rep<reps;rep++) {
                sz=query(q,mode,out,&inspected);
                digest+=checksum(out,sz);
            }
            double elapsed=(milliseconds()-t)/reps;
            if(!trial) continue;
            printf("%d,%d,%d,%d,%.8f,%llu",i,trial,mode,inspected,elapsed,(unsigned long long)digest);
            for(int k=0;k<sz;k++) printf(",%d:%d",out[k].id,out[k].votes);
            puts("");
        }
    }
    free(rows);
    return 0;
}
