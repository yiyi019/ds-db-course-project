-- 仅在独立 SQL Server 实验库中执行。需要一个已校验的 ItemCF 批次。
-- 仅复制推荐明细和两项原有键约束到本会话临时表，不改变业务表。
SET NOCOUNT ON;
SET XACT_ABORT ON;
SET STATISTICS IO OFF;
SET STATISTICS XML OFF;
IF @@TRANCOUNT<>0 THROW 50001,N'请在无活动事务的新会话执行',1;
DECLARE @seed bigint=(SELECT MAX(run_id) FROM dbo.Recommendations WHERE method='ItemCF' AND user_id=1);
IF @seed IS NULL THROW 50002,N'请先写入一批推荐',1;
SELECT method,user_id,rank_no,movie_id,score,is_fallback INTO #SeedRecs
FROM dbo.Recommendations WHERE run_id=@seed;
CREATE TABLE #BatchRecs(
 run_id bigint NOT NULL, method varchar(64) NOT NULL, user_id int NOT NULL,
 rank_no int NOT NULL, movie_id int NOT NULL, score float NOT NULL, is_fallback tinyint NOT NULL,
 PRIMARY KEY(run_id,method,user_id,rank_no), UNIQUE(run_id,method,user_id,movie_id));
CREATE TABLE #BeforeRecs(rank_no int PRIMARY KEY,title nvarchar(255),score float);
CREATE TABLE #AfterRecs(rank_no int PRIMARY KEY,title nvarchar(255),score float);
CREATE TABLE #Costs(batches int,indexed bit,build_us bigint,insert_us bigint,insert_rows int);
DECLARE @query nvarchar(max)=N'
 SELECT r.rank_no,m.title,r.score FROM #BatchRecs r JOIN dbo.Movies m ON m.movie_id=r.movie_id
 WHERE r.user_id=1 AND r.method=''ItemCF'' AND r.run_id=(SELECT MAX(run_id) FROM #BatchRecs
 WHERE user_id=1 AND method=''ItemCF'') ORDER BY rank_no OPTION(RECOMPILE);';
DECLARE @n int=0,@scale int=1,@mode int,@t datetime2,@build bigint,@cost bigint,@rows int;
WHILE @scale<=100
BEGIN
 WHILE @n<@scale
 BEGIN
  SET @n+=1;
  INSERT INTO #BatchRecs SELECT @n,method,user_id,rank_no,movie_id,score,is_fallback FROM #SeedRecs;
 END;
 SET @mode=0;
 WHILE @mode<=1
 BEGIN
  SET @build=NULL;
  IF @mode=1
  BEGIN
   SET @t=SYSDATETIME();
   CREATE INDEX IX_latest ON #BatchRecs(method,user_id,run_id DESC);
   SET @build=DATEDIFF_BIG(microsecond,@t,SYSDATETIME());
  END;
  UPDATE STATISTICS #BatchRecs WITH FULLSCAN;
  -- 先同样预热并保存结果，然后只对原查询输出逻辑读和实际计划。
  IF @mode=0 INSERT INTO #BeforeRecs EXEC sys.sp_executesql @query;
  ELSE INSERT INTO #AfterRecs EXEC sys.sp_executesql @query;
  SELECT @scale AS batches,@mode AS indexed,@seed AS source_run;
  SET STATISTICS IO ON;
  SET STATISTICS XML ON;
  EXEC sys.sp_executesql @query;
  SET STATISTICS XML OFF;
  SET STATISTICS IO OFF;
  BEGIN TRANSACTION;
  SET @t=SYSDATETIME();
  INSERT INTO #BatchRecs SELECT @n+1,method,user_id,rank_no,movie_id,score,is_fallback FROM #SeedRecs;
  SET @rows=@@ROWCOUNT;
  SET @cost=DATEDIFF_BIG(microsecond,@t,SYSDATETIME());
  ROLLBACK TRANSACTION;
  INSERT INTO #Costs VALUES(@scale,@mode,@build,@cost,@rows);
  SET @mode+=1;
 END;
 IF (SELECT COUNT(*) FROM #BeforeRecs)<>(SELECT k FROM dbo.Runs WHERE run_id=@seed)
    OR EXISTS(SELECT * FROM #BeforeRecs EXCEPT SELECT * FROM #AfterRecs)
    OR EXISTS(SELECT * FROM #AfterRecs EXCEPT SELECT * FROM #BeforeRecs)
    THROW 50003,N'候选索引前后的查询结果不一致或名次不完整',1;
 DROP INDEX IX_latest ON #BatchRecs;
 TRUNCATE TABLE #BeforeRecs;
 TRUNCATE TABLE #AfterRecs;
 SET @scale*=10;
END;
SELECT * FROM #Costs ORDER BY batches,indexed;
DROP TABLE #AfterRecs,#BeforeRecs,#BatchRecs,#SeedRecs,#Costs;
