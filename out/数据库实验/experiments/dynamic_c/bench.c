#include "store.h"
#include <inttypes.h>

typedef struct {int op; Row key;} Operation;
static const char *names[]={"array","sorted","hash","indexed","batch8","delta"};

static uint64_t execute(Store *s,Operation op,int *entity,int *scratch,int *visits) {
    Row key=op.key;
    if(op.op=='T') return popular(s,key.u,entity,scratch,visits);
    if(op.op=='F') return history(s,key.u,key.r,NULL,NULL,visits);
    if(op.op=='G') {
        int i=locate(s,key.u,key.m,visits);
        return i<0 ? 0 : s->a[i].r;
    }
    int result=mutate(s,op.op,key);
    if(result<0) exit(2);
    return result;
}
static uint64_t state(Store *s) {
    uint64_t total=0;
    for(int i=0;i<s->used;i++) if(s->a[i].r) {
        Row x=s->a[i];
        uint64_t key=(uint64_t)x.u*(s->movies+1)+x.m;
        total+=(key*11400714819323198485ULL) ^ ((uint64_t)x.r*1000003);
    }
    return total;
}

int main(int argc,char **argv) {
    int n,users,movies,count,trials,detail;
    if(argc!=2 || scanf("%d%d%d%d%d%d",&n,&users,&movies,&count,&trials,&detail)!=6 ||
        n<1 || n>10000000 || count<1 || count>10000 || movies<1 ||
        movies>100000 || users<1 || users>100000 || trials<1) return 2;
    Row *base=allocate(n,sizeof(Row));
    _Static_assert(sizeof(Row)==12,"32-bit int required");
    FILE *f=fopen(argv[1],"rb");
    if(!f || fread(base,sizeof(Row),n,f)!=(size_t)n) return 2;
    fclose(f);
    int *entity=allocate(movies+1,sizeof(int)),*scratch=allocate(3*(movies+1),sizeof(int));
    for(int i=1;i<=movies;i++) {
        if(scanf("%d",&entity[i])!=1 || entity[i]<1 || entity[i]>movies) return 2;
    }
    for(int i=0;i<n;i++) if(base[i].u<1 || base[i].u>users || base[i].m<1 ||
        base[i].m>movies || base[i].r<1 || base[i].r>5) return 2;
    Operation *ops=allocate(count,sizeof(Operation));
    for(int j=0;j<count;j++) {
        Row *x=&ops[j].key;
        if(scanf("%d%d%d%d",&ops[j].op,&x->u,&x->m,&x->r)!=4) return 2;
        if(x->u<1 || x->u>users || x->m<1 || x->m>movies) return 2;
    }
    uint64_t *expected=allocate(count,sizeof(uint64_t)),final=0;
    /* The sorted initial layout is independent of the request stream. */
    Row *sorted=allocate(n,sizeof(Row));
    memcpy(sorted,base,n*sizeof(Row));
    double start=milliseconds();
    qsort(sorted,n,sizeof(Row),cmp);
    double sort_ms=milliseconds()-start;
    for(int trial=0;trial<=trials;trial++) for(int j=0;j<6;j++) {
        int kind=(j+trial)%6;
        Store s;
        double t=milliseconds();
        if(!init(&s,kind==SORTED ? ARRAY : (Kind)kind,kind==SORTED ? sorted : base,
                 n,users,movies,detail ? n : n+count)) return 2;
        s.kind=(Kind)kind;
        double build=milliseconds()-t;
        double times[6]={0};
        uint64_t hash=0;
        int accepted=0;
        start=milliseconds();
        for(int i=0;i<count;i++) {
            int probes=0;
            double tick=milliseconds();
            uint64_t value=execute(&s,ops[i],entity,scratch,&probes);
            const char *keys="GFIDUT", *op=strchr(keys,ops[i].op);
            if(!op) return 2;
            int ix=(int)(op-keys);
            times[ix]+=milliseconds()-tick;
            if(ix>=2 && ix<=4) accepted+=value!=0;
            hash=hash*1000003ULL+value;
            if(!trial && !j) expected[i]=value;
            if(expected[i]!=value) {
                fprintf(stderr,"divergence: %s step %d\n",names[kind],i);
                return 4;
            }
            if(detail && trial==1)
                printf("trace,%s,%d,%c,%d,%d,%d,%" PRIu64 ",%d,%d\n",names[kind],i,
                       ops[i].op,ops[i].key.u,ops[i].key.m,ops[i].key.r,value,probes,s.size);
        }
        double elapsed=milliseconds()-start;
        uint64_t check=state(&s);
        if(!trial && !j) final=check;
        if(final!=check) return 5;
        if(trial && !detail) {
            printf("%s,%d,%d,%d,%zu,%zu,%d,%.6f,%.6f,%.6f,%.6f,%" PRIu64 ",%" PRIu64,
                   names[kind],trial,s.size,accepted,s.bytes,s.peak,s.rebuilds,
                   build,kind==SORTED?sort_ms:0,s.maintenance,elapsed,hash,check);
            for(int q=0;q<6;q++) printf(",%.6f",times[q]);
            puts("");
        }
        release(&s);
    }
    free(expected);free(sorted);free(ops);free(scratch);free(base);free(entity);
    return 0;
}
