-- Run film_map.sql from a verified F1 full run first in this same isolated session.
SET NOCOUNT ON;
SET XACT_ABORT ON;
IF (SELECT COUNT(*) FROM #Map)<>1682 OR (SELECT COUNT(*) FROM dbo.Ratings)<>100000
    THROW 51000,N'Expected the official fixture',1;
DECLARE @u int=1,@minYear int=1995,@minVotes int=0,@mask int=0,@k int=10;
CREATE TABLE #F(m int PRIMARY KEY,entity int,yr int,genre int,n int,votes int);
INSERT #F SELECT x.m,x.entity,x.yr,x.genre,COUNT(r.rating),
 SUM(CASE WHEN r.rating>=4 THEN 1 ELSE 0 END)
 FROM #Map x LEFT JOIN dbo.Ratings r ON r.movie_id=x.m
 GROUP BY x.m,x.entity,x.yr,x.genre;
CREATE TABLE #Seen(u int,entity int,PRIMARY KEY(u,entity));
INSERT #Seen SELECT DISTINCT r.user_id,x.entity FROM dbo.Ratings r JOIN #Map x ON x.m=r.movie_id;
CREATE TABLE #Answers(variant int,rnk int,m int,votes int,PRIMARY KEY(variant,rnk));
DECLARE @v int=0;
WHILE @v<2
BEGIN
 IF @v=1 CREATE INDEX IX_candidates ON #F(n,yr,entity,votes DESC,m);
 SET STATISTICS IO ON;
 SET STATISTICS TIME ON;
 ;WITH candidates AS (
   SELECT m,votes,ROW_NUMBER() OVER(PARTITION BY entity ORDER BY votes DESC,m) pos
   FROM #F f WHERE yr>=@minYear AND n>=@minVotes AND (@mask=0 OR (genre & @mask)<>0)
   AND NOT EXISTS(SELECT 1 FROM #Seen s WHERE s.u=@u AND s.entity=f.entity)
 )
 INSERT #Answers SELECT TOP (@k) @v,ROW_NUMBER() OVER(ORDER BY votes DESC,m),m,votes
 FROM candidates WHERE pos=1 ORDER BY votes DESC,m OPTION(RECOMPILE);
 SET STATISTICS TIME OFF;
 SET STATISTICS IO OFF;
 SET @v+=1;
END;
IF EXISTS (SELECT rnk,m,votes FROM #Answers GROUP BY rnk,m,votes HAVING COUNT(*)<>2)
 THROW 51001,N'Rank mismatch',1;
SELECT * FROM #Answers ORDER BY variant,rnk;
