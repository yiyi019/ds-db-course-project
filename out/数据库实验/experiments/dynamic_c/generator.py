"""Sparse generation. Unique pairs without allocating a users × movies matrix."""
import numpy as np


def synthetic(users,movies,n,distribution,seed):
    if n%users or not 0<n<=users*movies or movies<1000:
        raise ValueError("require a positive fixed degree and at least 1000 items")
    rng = np.random.default_rng(seed)
    degree = n//users
    rows = np.empty((users,degree,3),dtype=np.int32)
    rows[:,:,0]=np.arange(1,users+1)[:,None]
    rows[:,:,2]=rng.integers(1,6,size=(users,degree),dtype=np.int32)
    # Piecewise uniform: strata take increasing catalogue shares.
    if distribution=="uniform":
        portions=[(movies,degree)]
    elif distribution=="hot":
        portions=[(max(movies//100,degree),degree*4//5),(movies,degree-degree*4//5)]
    elif distribution=="tail":
        portions=[(max(movies//100,degree),degree//3),(movies//10,degree//3),
                  (movies,degree-2*(degree//3))]
    else:
        raise ValueError(distribution)
    first=at=0
    for end,width in portions:
        if end-first<width:
            raise ValueError("not enough unique films")
        # Sample without replacement; each user receives their own permutation.
        for row in rows:
            row[at:at+width,1] = first+1+rng.choice(end-first,width,replace=False)
        first,at=end,at+width
    rng.shuffle(rows,axis=0)
    return rows.reshape(n,3)


def candidates(count,distribution,seed):
    """C2 also calls this for adversarial all-tie and monotone inputs."""
    rng=np.random.default_rng(seed)
    ids=np.arange(1,count+1,dtype=np.int32)
    if distribution=="ties":
        votes=np.full(count,7)
    elif distribution=="ascending":
        votes=ids
    elif distribution=="descending":
        votes=ids[::-1]
    elif distribution=="uniform":
        votes=rng.integers(0,501,size=count)
    elif distribution=="tail":
        votes=np.minimum(1000,rng.zipf(1.7,count))
    else:
        raise ValueError(distribution)
    return np.column_stack([ids,votes]).astype(np.int32)

