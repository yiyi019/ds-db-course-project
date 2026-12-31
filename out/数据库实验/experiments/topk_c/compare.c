#include "selection.h"
#include <inttypes.h>

static void partition_prefix(Pick *a,int n,int k) {
    int l=0,r=n-1;
    while(l<r) {
        int i=l,j=r;
        Pick pivot=a[l+(r-l)/2];
        while(i<=j) {
            while(better(a[i],pivot)) i++;
            while(better(pivot,a[j])) j--;
            if(i<=j) { swap_pick(a+i,a+j); ++i; --j; }
        }
        if(k<=j+1) r=j;
        else if(k>=i) l=i;
        else break;
    }
    qsort(a,k,sizeof(Pick),compare_pick);
}

/* Stable counting sort. The input is always enumerated by increasing film ID. */
static void select_k(int method, Pick *a, int n, int k, Pick *out, int *offset, int range) {
    if(k<=0) return;
    if(method==1) {
        int count=0;
        for(int i=0;i<n;i++) offer(out,&count,k,a[i]);
        finish_heap(out,count);
    } else if(method==3) {
        memset(offset,0,range*sizeof(int));
        for(int j=0;j<n;j++) offset[a[j].votes]++;
        int base=0;
        for(int j=range-1;j>=0;--j) {
            int next=base+offset[j]; offset[j]=base; base=next;
        }
        for(int j=0;j<n;j++) {
            int idx=offset[a[j].votes]++;
            if(idx<k) out[idx]=a[j];
        }
    } else {
        if(method==0) qsort(a,n,sizeof(Pick),compare_pick);
        else partition_prefix(a,n,k);
        memcpy(out,a,k*sizeof(Pick));
    }
}

int main(void) {
    int n,trials,trace;
    if(scanf("%d%d%d",&n,&trials,&trace)!=3 || n<0 || n>1000000 || trials<1) return 2;
    Pick *src=allocate(n,sizeof(Pick)),*a=allocate(n,sizeof(Pick));
    Pick *gold=allocate(n,sizeof(Pick)),*out=allocate(n,sizeof(Pick));
    int range=1;
    for(int i=0;i<n;i++) {
        if(scanf("%d%d",&src[i].id,&src[i].votes)!=2 || src[i].votes<0 ||
           src[i].votes>10000000 || (i && src[i].id<=src[i-1].id)) return 2;
        if(src[i].votes>=range) range=src[i].votes+1;
    }
    int *offset=allocate(range,sizeof(int));
    memcpy(gold,src,n*sizeof(Pick));
    qsort(gold,n,sizeof(Pick),compare_pick);
    if(trace) {
        int used=0;
        for(int i=0;i<n;i++) {
            offer(a,&used,3,src[i]);
            printf("%d,%d,%d",i,src[i].id,src[i].votes);
            for(int j=0;j<used;j++) printf(",%d",a[j].id);
            puts("");
        }
    } else {
        int lengths[]={-1,0,5,10,20,50,100,500};
        const char *names[]={"sort","heap","quickselect","bucket"};
        for(int ix=0;ix<8;ix++) {
            int k=lengths[ix]<0?0:(lengths[ix]>n?n:lengths[ix]);
            int reps=n>0 ? 25000/n+1:1;
            if(reps>100) reps=100;
            for(int trial=0;trial<=trials;trial++) for(int j=0;j<4;j++) {
                int alg=(trial+j)%4;
                double copy=0,selection=0;
                uint64_t sum=0;
                for(int rep=0;rep<reps;rep++) {
                    double start=milliseconds();
                    memcpy(a,src,n*sizeof(Pick));
                    double mid=milliseconds();
                    select_k(alg,a,n,k,out,offset,range);
                    double stop=milliseconds();
                    copy+=mid-start; selection+=stop-mid;
                    if(memcmp(out,gold,k*sizeof(Pick))) return 4;
                    sum+=checksum(out,k);
                }
                if(trial>0) printf("%s,%d,%d,%d,%d,%d,%.6f,%.6f,%" PRIu64 "\n",
                     names[alg],trial,lengths[ix],k,range,reps,copy/reps,selection/reps,sum);
            }
        }
    }
    free(a);free(src);free(gold);free(out);free(offset);
    return 0;
}
