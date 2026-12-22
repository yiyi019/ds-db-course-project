SET NOCOUNT ON;
SELECT movie_id,rating,rated_at FROM dbo.Ratings WHERE user_id=1 ORDER BY rated_at DESC,movie_id;
GO
SELECT AVG(CAST(rating AS float)) AS mean_score FROM dbo.Ratings WHERE movie_id=50;
GO
SELECT r.user_id,m.title,r.rating FROM dbo.Ratings r
JOIN dbo.Movies m ON r.movie_id=m.movie_id WHERE r.user_id=1 ORDER BY r.movie_id;
GO
SELECT TOP (10) movie_id,COUNT(*) AS votes FROM dbo.Ratings GROUP BY movie_id ORDER BY votes DESC,movie_id;
GO
SELECT movie_id,AVG(CAST(rating AS float)) AS mean_score,COUNT(*) AS votes FROM dbo.Ratings
GROUP BY movie_id HAVING AVG(CAST(rating AS float))>4 AND COUNT(*)>50 ORDER BY mean_score DESC,movie_id;
GO
SELECT r.rank_no,m.title,r.score FROM dbo.Recommendations r JOIN dbo.Movies m ON m.movie_id=r.movie_id
WHERE r.user_id=1 AND r.method='ItemCF' AND r.run_id=(SELECT MAX(run_id) FROM dbo.Recommendations
 WHERE user_id=1 AND method='ItemCF') ORDER BY rank_no;
GO
SELECT b.run_id,b.created_at,b.dataset_sha256,b.split_id,b.profile,b.seed,b.k,b.positive_at,
 m.method,m.model_version,m.params,m.valid_users,m.hits,m.precision_at_k,m.recall_at_k,
 m.ndcg_at_k,m.coverage,r.user_id,r.rank_no,r.movie_id,r.score,r.is_fallback
FROM dbo.Runs b JOIN dbo.ModelResults m ON b.run_id=m.run_id
JOIN dbo.Recommendations r ON r.run_id=m.run_id AND r.method=m.method
WHERE r.user_id=1 ORDER BY b.run_id,m.method,r.rank_no;
GO
SELECT b.run_id,b.split_id,r.method,COUNT(*) AS recommendations,
 SUM(CASE WHEN s.part IN ('A','V') THEN 1 ELSE 0 END) AS forbidden_seen,
 SUM(CASE WHEN s.part='T' AND t.rating>=b.positive_at THEN 1 ELSE 0 END) AS actual_hits,
 SUM(CAST(r.is_fallback AS int)) AS fallback_slots
FROM dbo.Runs b JOIN dbo.Recommendations r ON b.run_id=r.run_id
LEFT JOIN dbo.RatingSplits s ON s.split_id=b.split_id AND s.user_id=r.user_id AND s.movie_id=r.movie_id
LEFT JOIN dbo.Ratings t ON t.user_id=s.user_id AND t.movie_id=s.movie_id
GROUP BY b.run_id,b.split_id,r.method ORDER BY b.run_id,r.method;
