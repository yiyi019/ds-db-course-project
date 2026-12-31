-- D1. In an isolated v3 lab session only. All writes go to local temp tables.
-- tempdb COMMIT timings do not estimate durable user database log flushes.
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET LOCK_TIMEOUT 5000;
IF @@TRANCOUNT<>0 THROW 51000,N'Use a fresh session',1;
-- Match SQLite D1: latest ua/fixed10 experiment, never a baseline or ub/selected run.
DECLARE @seed bigint=(SELECT MAX(run_id) FROM dbo.Runs WHERE split_id='ua' AND profile='fixed10');
DECLARE @k int=(SELECT k FROM dbo.Runs WHERE run_id=@seed),
 @users int=(SELECT COUNT(*) FROM dbo.Users),
 @models int=(SELECT COUNT(*) FROM dbo.ModelResults WHERE run_id=@seed);
IF @seed IS NULL OR @models NOT IN (4,5) OR @users<2 OR
 (SELECT COUNT(*) FROM dbo.ModelResults WHERE run_id=@seed AND
  method IN ('Popular','ItemCF','ItemCF-IUF','IUF-Weighted'))<>4 OR
 EXISTS(SELECT 1 FROM dbo.ModelResults WHERE run_id=@seed AND
  method NOT IN ('Popular','ItemCF','ItemCF-IUF','IUF-Weighted','EASE'))
 THROW 51009,N'Expected a four- or five-model ua fixed10 run',1;
DECLARE @expected int=@models*@users*@k;
SELECT method,user_id AS u,rank_no AS pos,movie_id AS m,score,is_fallback AS pad
 INTO #Seed FROM dbo.Recommendations WHERE run_id=@seed;
IF (SELECT COUNT(*) FROM #Seed)<>@expected OR (SELECT COUNT(*) FROM dbo.Ratings)<>100000
 OR EXISTS(SELECT 1 FROM #Seed GROUP BY method,u HAVING COUNT(*)<>@k OR MIN(pos)<>1 OR MAX(pos)<>@k)
 THROW 51001,N'Check source rows',1;
SELECT @seed AS seed_run,@users AS users_in_batch,@models AS model_count,@k AS k,@expected AS seed_rows;
SELECT TOP(500) user_id AS u,movie_id AS m,rating INTO #New FROM dbo.Ratings ORDER BY user_id,movie_id;
CREATE TABLE #Stats(trial int,variant int,op varchar(20),rows_written int,statement_us bigint,
 commit_us bigint,allocated_pages bigint,index_pages bigint,build_us bigint);
CREATE TABLE #Ranks(trial int,variant int,u int,b int,pos int,m int);
DECLARE @trial int=0,@leg int,@idx int,@b int,@u int,@op int,@n int,@t datetime2(7),
 @s datetime2(7),@e datetime2(7),@buildR bigint,@buildB bigint,@obj int,@base int;
WHILE @trial<=10
BEGIN
 SET @leg=0;
 WHILE @leg<2
 BEGIN
  SET @idx=(@trial+@leg)%2;
  CREATE TABLE #R(u int NOT NULL,m int NOT NULL,rating tinyint NOT NULL,PRIMARY KEY(u,m));
  INSERT #R SELECT user_id,movie_id,rating FROM dbo.Ratings x WHERE NOT EXISTS(
   SELECT 1 FROM #New a WHERE a.u=x.user_id AND a.m=x.movie_id);
  SELECT TOP(500) u,m INTO #Edit FROM #R WHERE rating=3 ORDER BY u,m;
  CREATE TABLE #B(b int NOT NULL,method varchar(64) NOT NULL,u int NOT NULL,pos int NOT NULL,
   m int NOT NULL,score float,pad tinyint,PRIMARY KEY(b,method,u,pos),UNIQUE(b,method,u,m));
  SET @b=1;
  WHILE @b<=10
  BEGIN
   INSERT #B SELECT @b,* FROM #Seed WHERE @b=1 OR u<>1;
   SET @b+=1;
  END;
  SET @base=(SELECT COUNT(*) FROM #B);
  IF @base<>10*@expected-9*@models*@k THROW 51010,N'History size mismatch',1;
  SET @buildR=0;
  SET @buildB=0;
  IF @idx=1
  BEGIN
   SET @t=SYSDATETIME();
   CREATE INDEX IX_movie ON #R(m) INCLUDE(rating);
   SET @buildR=DATEDIFF_BIG(microsecond,@t,SYSDATETIME());
   SET @t=SYSDATETIME();
   CREATE INDEX IX_latest ON #B(method,u,b DESC);
   SET @buildB=DATEDIFF_BIG(microsecond,@t,SYSDATETIME());
  END;
  UPDATE STATISTICS #B WITH FULLSCAN;
  UPDATE STATISTICS #R WITH FULLSCAN;
  SELECT @trial AS trial,@idx AS indexed,@base AS rows_before;
  SET STATISTICS IO ON;
  SET STATISTICS TIME ON;
  SELECT COUNT(*) AS n,AVG(CONVERT(float,rating)) AS mean_rating FROM #R WHERE m=50;
  SET @u=1;
  WHILE @u<=999
  BEGIN
   INSERT #Ranks SELECT @trial,@idx,@u,b,pos,m FROM #B
    WHERE u=@u AND method='ItemCF' AND b=(SELECT MAX(b) FROM #B WHERE u=@u AND method='ItemCF')
    OPTION(RECOMPILE);
   SET @u=CASE @u WHEN 1 THEN 2 WHEN 2 THEN 999 ELSE 1000 END;
  END;
  SET STATISTICS TIME OFF;
  SET STATISTICS IO OFF;
  IF (SELECT COUNT(*) FROM #Ranks WHERE trial=@trial AND variant=@idx)<>2*@k OR EXISTS(
    SELECT 1 FROM #Ranks WHERE u=999 OR (u=1 AND b<>1) OR (u=2 AND b<>10))
    THROW 51002,N'Unexpected latest run',1;
  SET @op=1;
  WHILE @op<=4
  BEGIN
   BEGIN TRANSACTION;
   SET @t=SYSDATETIME();
   IF @op=1 INSERT #R SELECT * FROM #New;
   ELSE IF @op=2 UPDATE r SET rating=4 FROM #R r JOIN #Edit x ON x.u=r.u AND x.m=r.m;
   ELSE IF @op=3 DELETE r FROM #R r JOIN #New x ON x.u=r.u AND x.m=r.m;
   ELSE INSERT #B SELECT 11+@trial,* FROM #Seed;
   SELECT @n=@@ROWCOUNT,@s=SYSDATETIME();
   IF @n<>CASE WHEN @op=4 THEN @expected ELSE 500 END THROW 51003,N'Write mismatch',1;
   COMMIT;
   SET @e=SYSDATETIME();
   IF @op<=3 AND (SELECT COUNT(*) FROM #R)<>CASE WHEN @op=3 THEN 99500 ELSE 100000 END
    THROW 51004,N'Rating count',1;
   IF @op=2 AND (SELECT SUM(CONVERT(int,r.rating)) FROM #R r JOIN #Edit x ON x.u=r.u AND x.m=r.m)<>2000
    THROW 51005,N'Rating aggregate',1;
   IF @op=4 AND (SELECT COUNT(*) FROM #B WHERE b=11+@trial)<>@expected THROW 51006,N'Append',1;
   SET @obj=CASE WHEN @op=4 THEN OBJECT_ID('tempdb..#B') ELSE OBJECT_ID('tempdb..#R') END;
   INSERT #Stats SELECT @trial,@idx,CHOOSE(@op,'insert','update','delete','append'),@n,
    DATEDIFF_BIG(microsecond,@t,@s),DATEDIFF_BIG(microsecond,@s,@e),
    SUM(au.total_pages),SUM(CASE WHEN i.name IN ('IX_movie','IX_latest') THEN au.used_pages ELSE 0 END),
    CASE WHEN @op=4 THEN @buildB ELSE @buildR END
    FROM tempdb.sys.partitions p JOIN tempdb.sys.indexes i ON p.object_id=i.object_id AND i.index_id=p.index_id
    JOIN tempdb.sys.allocation_units au ON p.hobt_id=au.container_id
    WHERE p.object_id=@obj AND au.type=1;
   SET @op+=1;
  END;
  DELETE FROM #B WHERE b=11+@trial;
  IF (SELECT COUNT(*) FROM #B)<>@base THROW 51007,N'Restore',1;
  DROP TABLE #Edit,#R,#B;
  SET @leg+=1;
 END;
 IF EXISTS(SELECT u,b,pos,m FROM #Ranks WHERE trial=@trial GROUP BY u,b,pos,m HAVING COUNT(*)<>2)
  THROW 51008,N'Rank mismatch',1;
 SET @trial+=1;
END;
-- Trial zero is warm-up. Collect actual plans separately, outside timing.
SELECT * FROM #Stats ORDER BY trial,op,variant;
SELECT * FROM #Ranks ORDER BY trial,variant,u,pos;
