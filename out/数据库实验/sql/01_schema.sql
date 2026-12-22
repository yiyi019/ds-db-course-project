CREATE TABLE dbo.SchemaInfo(
 schema_version int NOT NULL PRIMARY KEY CHECK(schema_version=3));
INSERT INTO dbo.SchemaInfo(schema_version) VALUES(3);

CREATE TABLE dbo.Users(
 user_id int NOT NULL PRIMARY KEY, age int NOT NULL CHECK(age BETWEEN 1 AND 120),
 gender char(1) NOT NULL CHECK(gender IN ('M','F')), occupation nvarchar(64) NOT NULL);
CREATE TABLE dbo.Movies(
 movie_id int NOT NULL PRIMARY KEY, title nvarchar(255) NOT NULL, release_date date NULL);
CREATE TABLE dbo.Ratings(
 user_id int NOT NULL REFERENCES dbo.Users(user_id), movie_id int NOT NULL REFERENCES dbo.Movies(movie_id),
 rating tinyint NOT NULL CHECK(rating BETWEEN 1 AND 5), rated_at bigint NOT NULL CHECK(rated_at>0),
 PRIMARY KEY(user_id,movie_id));
CREATE INDEX IX_movie ON dbo.Ratings(movie_id) INCLUDE(rating);

CREATE TABLE dbo.SplitSets(split_id varchar(32) NOT NULL PRIMARY KEY);
CREATE TABLE dbo.RatingSplits(
 split_id varchar(32) NOT NULL REFERENCES dbo.SplitSets(split_id),
 user_id int NOT NULL, movie_id int NOT NULL, part char(1) NOT NULL CHECK(part IN ('A','V','T')),
 PRIMARY KEY(split_id,user_id,movie_id), FOREIGN KEY(user_id,movie_id) REFERENCES dbo.Ratings(user_id,movie_id));
CREATE TABLE dbo.Runs(
 run_id bigint NOT NULL PRIMARY KEY, created_at datetime2 NOT NULL,
 dataset_sha256 char(64) NOT NULL, split_id varchar(32) NOT NULL REFERENCES dbo.SplitSets(split_id),
 profile varchar(32) NOT NULL, seed int NOT NULL, k int NOT NULL CHECK(k BETWEEN 1 AND 10),
 positive_at tinyint NOT NULL CHECK(positive_at BETWEEN 1 AND 5));
CREATE TABLE dbo.ModelResults(
 run_id bigint NOT NULL REFERENCES dbo.Runs(run_id), method varchar(64) NOT NULL,
 model_version int NOT NULL CHECK(model_version>0), params nvarchar(1024) NOT NULL,
 valid_users int NOT NULL CHECK(valid_users>0), hits int NOT NULL CHECK(hits>=0),
 precision_at_k float NOT NULL CHECK(precision_at_k BETWEEN 0 AND 1),
 recall_at_k float NOT NULL CHECK(recall_at_k BETWEEN 0 AND 1),
 ndcg_at_k float NOT NULL CHECK(ndcg_at_k BETWEEN 0 AND 1),
 coverage float NOT NULL CHECK(coverage BETWEEN 0 AND 1), PRIMARY KEY(run_id,method));
CREATE TABLE dbo.Recommendations(
 run_id bigint NOT NULL, method varchar(64) NOT NULL,
 user_id int NOT NULL REFERENCES dbo.Users(user_id),
 rank_no int NOT NULL CHECK(rank_no BETWEEN 1 AND 10),
 movie_id int NOT NULL REFERENCES dbo.Movies(movie_id), score float NOT NULL,
 is_fallback tinyint NOT NULL CHECK(is_fallback IN (0,1)),
 PRIMARY KEY(run_id,method,user_id,rank_no), UNIQUE(run_id,method,user_id,movie_id),
 FOREIGN KEY(run_id,method) REFERENCES dbo.ModelResults(run_id,method));
