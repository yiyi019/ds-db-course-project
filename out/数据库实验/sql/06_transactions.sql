-- SQL Server, two fresh SSMS sessions on a private, disposable instance.
-- Run each numbered block separately in order. Keep A open until the end.
-- Use the same fresh tag in both sessions (SQLCMD mode). Global scratch tables
-- disappear when A and all active readers release them. Never reuse an old tag.
-- Both: set :setvar tag T1Tx_<unique_suffix> in SQLCMD mode before each block.
-- 0. Both
SET LOCK_TIMEOUT 1000;
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
SELECT @@SPID AS session_id,DB_NAME() AS db_name,is_read_committed_snapshot_on
 FROM sys.databases WHERE database_id=DB_ID();
SELECT is_read_committed_snapshot_on AS tempdb_rcsi FROM sys.databases WHERE name='tempdb';
-- 1. A
CREATE TABLE ##$(tag)_S(u int PRIMARY KEY,r int CHECK(r BETWEEN 1 AND 5));
CREATE TABLE ##$(tag)_B(b int PRIMARY KEY,done bit);
CREATE TABLE ##$(tag)_M(b int PRIMARY KEY);
CREATE TABLE ##$(tag)_D(b int,pos int,m int,PRIMARY KEY(b,pos));
INSERT ##$(tag)_S VALUES(1,3),(2,4);
INSERT ##$(tag)_B VALUES(1,1);
INSERT ##$(tag)_M VALUES(1);
INSERT ##$(tag)_D VALUES(1,1,10),(1,2,20);
-- 2. Both read 3 before either writes.
SELECT @@SPID, SYSDATETIME(),r FROM ##$(tag)_S WHERE u=1;
-- 3. A
UPDATE ##$(tag)_S SET r=4 WHERE u=1;
-- 4. B
UPDATE ##$(tag)_S SET r=5 WHERE u=1;
SELECT @@ROWCOUNT AS overwritten,r FROM ##$(tag)_S WHERE u=1;
UPDATE ##$(tag)_S SET r=3 WHERE u=1;
-- 5. Repeat block 2 on both then block 3 on A. B runs the following.
UPDATE ##$(tag)_S SET r=5 WHERE u=1 AND r=3;
IF @@ROWCOUNT<>0 THROW 51000,N'Conflict not detected',1;
-- 6. A
UPDATE ##$(tag)_S SET r=3 WHERE u=1;
BEGIN TRANSACTION;
UPDATE ##$(tag)_S SET r=5 WHERE u=1;
-- 7. B. Run during the transaction and after its end, also during blocks 9-11.
DECLARE @start datetime2(7)=SYSDATETIME();
BEGIN TRY
 SELECT r,(SELECT COUNT(*) FROM ##$(tag)_S WHERE r>=4) AS votes FROM ##$(tag)_S WHERE u=1;
 SELECT * FROM ##$(tag)_D WHERE b=(SELECT MAX(b) FROM ##$(tag)_B WHERE done=1) ORDER BY pos;
 SELECT @@SPID AS session_id,@@TRANCOUNT AS tx,DATEDIFF_BIG(microsecond,@start,SYSDATETIME()) AS us;
END TRY
BEGIN CATCH
 SELECT @@SPID AS session_id,ERROR_NUMBER() AS err,DATEDIFF_BIG(microsecond,@start,SYSDATETIME()) AS us;
 IF ERROR_NUMBER()<>1222 THROW;
END CATCH;
-- 8. A. Repeat 6-8 with COMMIT instead of ROLLBACK on the second pass.
ROLLBACK;
-- 9. A. Stop after 1, 2, then 3 INSERTs on successive passes. B executes 7.
BEGIN TRANSACTION;
INSERT ##$(tag)_B VALUES(2,0);
INSERT ##$(tag)_M VALUES(2);
INSERT ##$(tag)_D VALUES(2,1,20);
-- 10. A. Inject failure then rollback each time. B executes 7 again.
BEGIN TRY
 INSERT ##$(tag)_B VALUES(1,0);
END TRY
BEGIN CATCH
 IF @@TRANCOUNT>0 ROLLBACK;
 IF ERROR_NUMBER()<>2627 THROW;
END CATCH;
IF EXISTS(SELECT b FROM ##$(tag)_B WHERE b=2 UNION ALL SELECT b FROM ##$(tag)_M WHERE b=2
 UNION ALL SELECT b FROM ##$(tag)_D WHERE b=2) THROW 51001,N'Partial batch',1;
-- 11. A. Repeat block 9 with all three INSERTs, then run below.
INSERT ##$(tag)_D VALUES(2,2,10);
UPDATE ##$(tag)_B SET done=1 WHERE b=2;
COMMIT;
-- 12. Both. Start transactions, run 7 on both before either commits, then finish both.
BEGIN TRANSACTION;
SELECT * FROM ##$(tag)_D WHERE b=2 ORDER BY pos;
-- 13. Both
COMMIT;
SELECT @@TRANCOUNT AS remaining;
