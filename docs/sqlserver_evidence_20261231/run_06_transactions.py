"""D2 dual-session SQL Server transaction & concurrency runner for sql/06_transactions.sql.

Executes blocks 0..13 in exact comment order using two independent pyodbc connections
(Session A and Session B) against an isolated database (T1_DB) with a fresh global
temporary table tag. Saves structured JSON and human-readable log alongside this script.
"""
import json
import os
import sys
from pathlib import Path

import pyodbc


def open_session(server: str, database: str) -> pyodbc.Connection:
    driver = next(
        (
            d
            for d in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server")
            if d in pyodbc.drivers()
        ),
        None,
    )
    if not driver:
        raise RuntimeError("ODBC Driver 17/18 for SQL Server not found")
    conn_str = (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes"
    )
    # autocommit=True matches SSMS default: standalone statements autocommit,
    # while explicit BEGIN TRANSACTION stays open until COMMIT or ROLLBACK.
    return pyodbc.connect(conn_str, autocommit=True, timeout=10)


def exec_batch(con: pyodbc.Connection, sql: str):
    """Execute a T-SQL batch and return all result sets as lists of dicts."""
    cur = con.cursor()
    cur.execute(sql)
    result_sets = []
    while True:
        if cur.description is not None:
            cols = [c[0] for c in cur.description]
            rows = []
            for row in cur.fetchall():
                item = {}
                for k, v in zip(cols, row):
                    if isinstance(v, (bool, int, float, str)) or v is None:
                        item[k] = v
                    else:
                        item[k] = str(v)
                rows.append(item)
            result_sets.append(rows)
        if not cur.nextset():
            break
    cur.close()
    return result_sets


def run_block7(con: pyodbc.Connection, tag: str):
    """Execute Block 7 verbatim (reads S and latest done=1 batch from D, catches 1222)."""
    sql = f"""
DECLARE @start datetime2(7)=SYSDATETIME();
BEGIN TRY
 SELECT r,(SELECT COUNT(*) FROM ##{tag}_S WHERE r>=4) AS votes FROM ##{tag}_S WHERE u=1;
 SELECT b,pos,m FROM ##{tag}_D WHERE b=(SELECT MAX(b) FROM ##{tag}_B WHERE done=1) ORDER BY pos;
 SELECT @@SPID AS session_id,@@TRANCOUNT AS tx,DATEDIFF_BIG(microsecond,@start,SYSDATETIME()) AS us;
END TRY
BEGIN CATCH
 SELECT @@SPID AS session_id,ERROR_NUMBER() AS err,DATEDIFF_BIG(microsecond,@start,SYSDATETIME()) AS us;
 IF ERROR_NUMBER()<>1222 THROW;
END CATCH;
"""
    rsets = exec_batch(con, sql)
    parsed = {
        "lock_timeout_1222": False,
        "err": None,
        "us": None,
        "tx": None,
        "session_id": None,
        "s_row": None,
        "d_rows": None,
        "raw_result_sets": rsets,
    }
    for rs in rsets:
        if not rs:
            continue
        keys = set(rs[0].keys())
        if "err" in keys:
            parsed["err"] = rs[0]["err"]
            parsed["lock_timeout_1222"] = rs[0]["err"] == 1222
            parsed["us"] = rs[0]["us"]
            parsed["session_id"] = rs[0]["session_id"]
        elif "votes" in keys:
            parsed["s_row"] = rs[0]
        elif {"b", "pos", "m"} <= keys:
            parsed["d_rows"] = rs
        elif "tx" in keys and "us" in keys:
            parsed["session_id"] = rs[0]["session_id"]
            parsed["tx"] = rs[0]["tx"]
            parsed["us"] = rs[0]["us"]
    return parsed


def main():
    server = os.environ.get("T1_SERVER", "localhost")
    database = os.environ.get("T1_DB", "T1_MovieLab_FiveModel")
    tag = os.environ.get("T1_TX_TAG", "T1Tx_20261231")
    out_dir = Path(__file__).resolve().parent

    log_lines = []

    def log(msg: str):
        log_lines.append(msg)
        print(msg, flush=True)

    results = {
        "tag": tag,
        "database": database,
        "blocks": {},
        "checks": {},
    }

    con_a = open_session(server, database)
    con_b = open_session(server, database)
    try:
        # Verify global temp table prefix is unused
        chk = exec_batch(
            con_a,
            f"SELECT OBJECT_ID('tempdb..##{tag}_S') AS existing_obj;",
        )[0][0]["existing_obj"]
        if chk is not None:
            raise RuntimeError(f"Global temp table tag {tag} already exists")

        # --- Block 0: Both ---
        b0_sql = """
SET LOCK_TIMEOUT 1000;
SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
SELECT @@SPID AS session_id, DB_NAME() AS db_name,
       CAST(is_read_committed_snapshot_on AS int) AS is_read_committed_snapshot_on
 FROM sys.databases WHERE database_id=DB_ID();
SELECT CAST(is_read_committed_snapshot_on AS int) AS tempdb_rcsi
 FROM sys.databases WHERE name='tempdb';
"""
        a0 = exec_batch(con_a, b0_sql)
        b0 = exec_batch(con_b, b0_sql)
        b0_info = {
            "session_a": {**a0[0][0], **a0[1][0]},
            "session_b": {**b0[0][0], **b0[1][0]},
        }
        assert b0_info["session_a"]["session_id"] != b0_info["session_b"]["session_id"]
        results["blocks"]["block_0"] = b0_info
        log(
            f"[Block 0] A spid={b0_info['session_a']['session_id']} "
            f"(db={b0_info['session_a']['db_name']}, rcsi={b0_info['session_a']['is_read_committed_snapshot_on']}, "
            f"tempdb_rcsi={b0_info['session_a']['tempdb_rcsi']}); "
            f"B spid={b0_info['session_b']['session_id']} "
            f"(db={b0_info['session_b']['db_name']}, rcsi={b0_info['session_b']['is_read_committed_snapshot_on']}, "
            f"tempdb_rcsi={b0_info['session_b']['tempdb_rcsi']})"
        )

        # --- Block 1: A creates global temp tables and inserts initial values ---
        b1_sql = f"""
CREATE TABLE ##{tag}_S(u int PRIMARY KEY, r int CHECK(r BETWEEN 1 AND 5));
CREATE TABLE ##{tag}_B(b int PRIMARY KEY, done bit);
CREATE TABLE ##{tag}_M(b int PRIMARY KEY);
CREATE TABLE ##{tag}_D(b int, pos int, m int, PRIMARY KEY(b,pos));
INSERT ##{tag}_S VALUES(1,3),(2,4);
INSERT ##{tag}_B VALUES(1,1);
INSERT ##{tag}_M VALUES(1);
INSERT ##{tag}_D VALUES(1,1,10),(1,2,20);
SELECT @@TRANCOUNT AS tx,
       (SELECT COUNT(*) FROM ##{tag}_S) AS s_rows,
       (SELECT COUNT(*) FROM ##{tag}_B) AS b_rows,
       (SELECT COUNT(*) FROM ##{tag}_M) AS m_rows,
       (SELECT COUNT(*) FROM ##{tag}_D) AS d_rows;
"""
        a1 = exec_batch(con_a, b1_sql)[0][0]
        assert a1 == {"tx": 0, "s_rows": 2, "b_rows": 1, "m_rows": 1, "d_rows": 2}
        results["blocks"]["block_1"] = a1
        log(f"[Block 1] A created global temp tables ##{tag}_* and seeded initial rows: {a1}")

        # --- Block 2: Both read r=3 before either writes ---
        b2_sql = f"SELECT @@SPID AS session_id, CONVERT(varchar(30), SYSDATETIME(), 126) AS ts, r FROM ##{tag}_S WHERE u=1;"
        a2 = exec_batch(con_a, b2_sql)[0][0]
        b2 = exec_batch(con_b, b2_sql)[0][0]
        assert a2["r"] == 3 and b2["r"] == 3
        results["blocks"]["block_2"] = {"session_a": a2, "session_b": b2}
        log(f"[Block 2] A read r={a2['r']}, B read r={b2['r']}")

        # --- Block 3: A updates r=4 ---
        a3 = exec_batch(
            con_a,
            f"UPDATE ##{tag}_S SET r=4 WHERE u=1; SELECT @@ROWCOUNT AS affected, r FROM ##{tag}_S WHERE u=1;",
        )[0][0]
        assert a3 == {"affected": 1, "r": 4}
        results["blocks"]["block_3"] = a3
        log(f"[Block 3] A updated u=1 -> r={a3['r']} (affected={a3['affected']})")

        # --- Block 4: B blind-overwrites r=5, reads overwritten & r, resets r=3 ---
        b4_rsets = exec_batch(
            con_b,
            f"""
UPDATE ##{tag}_S SET r=5 WHERE u=1;
SELECT @@ROWCOUNT AS overwritten, r FROM ##{tag}_S WHERE u=1;
UPDATE ##{tag}_S SET r=3 WHERE u=1;
SELECT r AS reset_r FROM ##{tag}_S WHERE u=1;
""",
        )
        b4_info = {
            "overwritten": b4_rsets[0][0]["overwritten"],
            "after_b_write_r": b4_rsets[0][0]["r"],
            "after_reset_r": b4_rsets[1][0]["reset_r"],
        }
        assert b4_info == {"overwritten": 1, "after_b_write_r": 5, "after_reset_r": 3}
        results["blocks"]["block_4"] = b4_info
        results["checks"]["blind_overwrite_reproduced"] = True
        log(f"[Block 4] B blind overwrite confirmed: {b4_info}")

        # --- Block 5: Repeat Block 2 on both, Block 3 on A, conditional update on B ---
        a5_read = exec_batch(con_a, b2_sql)[0][0]
        b5_read = exec_batch(con_b, b2_sql)[0][0]
        assert a5_read["r"] == 3 and b5_read["r"] == 3
        a5_upd = exec_batch(
            con_a,
            f"UPDATE ##{tag}_S SET r=4 WHERE u=1; SELECT @@ROWCOUNT AS affected, r FROM ##{tag}_S WHERE u=1;",
        )[0][0]
        assert a5_upd == {"affected": 1, "r": 4}
        b5_cond = exec_batch(
            con_b,
            f"""
DECLARE @rc int;
UPDATE ##{tag}_S SET r=5 WHERE u=1 AND r=3;
SET @rc = @@ROWCOUNT;
IF @rc<>0 THROW 51000,N'Conflict not detected',1;
SELECT @rc AS rowcount_affected, r AS preserved_r FROM ##{tag}_S WHERE u=1;
""",
        )[0][0]
        assert b5_cond == {"rowcount_affected": 0, "preserved_r": 4}
        b5_info = {
            "repeat_block2": {"session_a": a5_read, "session_b": b5_read},
            "repeat_block3_a": a5_upd,
            "conditional_update_b": b5_cond,
        }
        results["blocks"]["block_5"] = b5_info
        results["checks"]["conditional_update_conflict_detected"] = True
        log(f"[Block 5] Conditional update conflict detected: rowcount={b5_cond['rowcount_affected']}, preserved_r={b5_cond['preserved_r']}")

        # --- Blocks 6-8: Two passes (Pass 1: ROLLBACK, Pass 2: COMMIT) ---
        b6_8_passes = []
        for pass_idx, action in enumerate(("ROLLBACK", "COMMIT"), start=1):
            a6 = exec_batch(
                con_a,
                f"""
UPDATE ##{tag}_S SET r=3 WHERE u=1;
BEGIN TRANSACTION;
UPDATE ##{tag}_S SET r=5 WHERE u=1;
SELECT @@TRANCOUNT AS tx, r AS uncommitted_r FROM ##{tag}_S WHERE u=1;
""",
            )[0][0]
            assert a6 == {"tx": 1, "uncommitted_r": 5}
            b7_during = run_block7(con_b, tag)
            a8 = exec_batch(
                con_a,
                f"{action}; SELECT @@TRANCOUNT AS tx, r AS post_r FROM ##{tag}_S WHERE u=1;",
            )[0][0]
            assert a8["tx"] == 0
            expected_post_r = 3 if action == "ROLLBACK" else 5
            expected_votes = 1 if action == "ROLLBACK" else 2
            assert a8["post_r"] == expected_post_r
            b7_after = run_block7(con_b, tag)
            assert not b7_after["lock_timeout_1222"]
            assert b7_after["s_row"] == {"r": expected_post_r, "votes": expected_votes}
            assert b7_after["d_rows"] == [
                {"b": 1, "pos": 1, "m": 10},
                {"b": 1, "pos": 2, "m": 20},
            ]
            # Validate no dirty read during transaction
            if b7_during["lock_timeout_1222"]:
                during_mode = "lock_timeout_1222"
            else:
                assert b7_during["s_row"]["r"] == 3, "Dirty read detected!"
                during_mode = "rcsi_old_snapshot"
            pass_rec = {
                "pass": pass_idx,
                "action": action,
                "block6_a": a6,
                "block7_b_during": {k: v for k, v in b7_during.items() if k != "raw_result_sets"},
                "during_behavior": during_mode,
                "block8_a": a8,
                "block7_b_after": {k: v for k, v in b7_after.items() if k != "raw_result_sets"},
            }
            b6_8_passes.append(pass_rec)
            log(
                f"[Blocks 6-8 Pass {pass_idx} ({action})] "
                f"during={during_mode} (err={b7_during['err']}, us={b7_during['us']}); "
                f"after: r={b7_after['s_row']['r']}, votes={b7_after['s_row']['votes']}, us={b7_after['us']}"
            )
        results["blocks"]["blocks_6_8"] = b6_8_passes
        results["checks"]["no_dirty_read_blocks_6_8"] = True

        # --- Blocks 9-10: 3 passes stopping after 1, 2, then 3 INSERTs ---
        insert_stmts = [
            f"INSERT ##{tag}_B VALUES(2,0);",
            f"INSERT ##{tag}_M VALUES(2);",
            f"INSERT ##{tag}_D VALUES(2,1,20);",
        ]
        b9_10_passes = []
        for stop_after in (1, 2, 3):
            a9_sql = (
                "BEGIN TRANSACTION;\n"
                + "\n".join(insert_stmts[:stop_after])
                + "\nSELECT @@TRANCOUNT AS tx;"
            )
            a9 = exec_batch(con_a, a9_sql)[0][0]
            assert a9["tx"] == 1
            b7_during = run_block7(con_b, tag)
            if b7_during["lock_timeout_1222"]:
                during_mode = "lock_timeout_1222"
            else:
                # If RCSI were enabled, B must still only see batch 1 (never batch 2)
                assert b7_during["d_rows"] == [
                    {"b": 1, "pos": 1, "m": 10},
                    {"b": 1, "pos": 2, "m": 20},
                ]
                during_mode = "rcsi_old_snapshot_b1"
            assert b7_during["d_rows"] is None or all(row["b"] == 1 for row in b7_during["d_rows"])

            # Block 10: A injects PK violation 2627, rolls back, verifies zero partial rows
            a10_sql = f"""
DECLARE @err int = NULL;
BEGIN TRY
 INSERT ##{tag}_B VALUES(1,0);
END TRY
BEGIN CATCH
 SET @err = ERROR_NUMBER();
 IF @@TRANCOUNT>0 ROLLBACK;
 IF @err<>2627 THROW;
END CATCH;
IF EXISTS(SELECT b FROM ##{tag}_B WHERE b=2 UNION ALL SELECT b FROM ##{tag}_M WHERE b=2
 UNION ALL SELECT b FROM ##{tag}_D WHERE b=2) THROW 51001,N'Partial batch',1;
SELECT @err AS caught_err, @@TRANCOUNT AS tx,
       (SELECT COUNT(*) FROM ##{tag}_B WHERE b=2) AS b2_rows,
       (SELECT COUNT(*) FROM ##{tag}_M WHERE b=2) AS m2_rows,
       (SELECT COUNT(*) FROM ##{tag}_D WHERE b=2) AS d2_rows;
"""
            a10 = exec_batch(con_a, a10_sql)[0][0]
            assert a10 == {"caught_err": 2627, "tx": 0, "b2_rows": 0, "m2_rows": 0, "d2_rows": 0}

            # B executes Block 7 again after rollback
            b7_after = run_block7(con_b, tag)
            assert not b7_after["lock_timeout_1222"]
            assert b7_after["d_rows"] == [
                {"b": 1, "pos": 1, "m": 10},
                {"b": 1, "pos": 2, "m": 20},
            ]
            pass_rec = {
                "stop_after_inserts": stop_after,
                "block9_a_tx": a9["tx"],
                "block7_b_during": {k: v for k, v in b7_during.items() if k != "raw_result_sets"},
                "during_behavior": during_mode,
                "block10_a": a10,
                "block7_b_after_rollback": {k: v for k, v in b7_after.items() if k != "raw_result_sets"},
            }
            b9_10_passes.append(pass_rec)
            log(
                f"[Blocks 9-10 stop_after={stop_after}] "
                f"during={during_mode} (err={b7_during['err']}, us={b7_during['us']}); "
                f"A injected PK err={a10['caught_err']}, rollback tx={a10['tx']}, residual_b2=0; "
                f"B after rollback sees d_rows={b7_after['d_rows']} (us={b7_after['us']})"
            )
        results["blocks"]["blocks_9_10"] = b9_10_passes
        results["checks"]["no_partial_batch_visible"] = True
        results["checks"]["pk_2627_rollback_clean_all_3_passes"] = True

        # --- Block 11: A repeats Block 9 (all 3 INSERTs) + 4th INSERT + done=1 + COMMIT ---
        a11_pre = exec_batch(
            con_a,
            f"""
BEGIN TRANSACTION;
INSERT ##{tag}_B VALUES(2,0);
INSERT ##{tag}_M VALUES(2);
INSERT ##{tag}_D VALUES(2,1,20);
INSERT ##{tag}_D VALUES(2,2,10);
UPDATE ##{tag}_B SET done=1 WHERE b=2;
SELECT @@TRANCOUNT AS tx;
""",
        )[0][0]
        assert a11_pre["tx"] == 1
        # B runs Block 7 while Block 11 transaction is still uncommitted
        b7_during_11 = run_block7(con_b, tag)
        if b7_during_11["lock_timeout_1222"]:
            b11_during_mode = "lock_timeout_1222"
        else:
            assert b7_during_11["d_rows"] == [
                {"b": 1, "pos": 1, "m": 10},
                {"b": 1, "pos": 2, "m": 20},
            ]
            b11_during_mode = "rcsi_old_snapshot_b1"

        a11_commit = exec_batch(con_a, "COMMIT; SELECT @@TRANCOUNT AS tx;")[0][0]
        assert a11_commit["tx"] == 0
        b7_after_11 = run_block7(con_b, tag)
        assert not b7_after_11["lock_timeout_1222"]
        assert b7_after_11["d_rows"] == [
            {"b": 2, "pos": 1, "m": 20},
            {"b": 2, "pos": 2, "m": 10},
        ]
        results["blocks"]["block_11"] = {
            "a_before_commit_tx": a11_pre["tx"],
            "block7_b_during_uncommitted": {k: v for k, v in b7_during_11.items() if k != "raw_result_sets"},
            "during_behavior": b11_during_mode,
            "a_after_commit_tx": a11_commit["tx"],
            "block7_b_after_commit": {k: v for k, v in b7_after_11.items() if k != "raw_result_sets"},
        }
        results["checks"]["batch2_atomic_commit_visible"] = True
        log(
            f"[Block 11] during_uncommitted={b11_during_mode} (err={b7_during_11['err']}, us={b7_during_11['us']}); "
            f"after COMMIT B sees d_rows={b7_after_11['d_rows']} (us={b7_after_11['us']})"
        )

        # --- Block 12: Both start transactions, read b=2, and run Block 7 before either commits ---
        b12_sql = f"BEGIN TRANSACTION; SELECT b,pos,m FROM ##{tag}_D WHERE b=2 ORDER BY pos; SELECT @@TRANCOUNT AS tx;"
        a12 = exec_batch(con_a, b12_sql)
        b12 = exec_batch(con_b, b12_sql)
        expected_b2 = [{"b": 2, "pos": 1, "m": 20}, {"b": 2, "pos": 2, "m": 10}]
        assert a12[0] == expected_b2 and a12[1][0]["tx"] == 1
        assert b12[0] == expected_b2 and b12[1][0]["tx"] == 1
        a7_in_12 = run_block7(con_a, tag)
        b7_in_12 = run_block7(con_b, tag)
        assert not a7_in_12["lock_timeout_1222"] and a7_in_12["tx"] == 1 and a7_in_12["d_rows"] == expected_b2
        assert not b7_in_12["lock_timeout_1222"] and b7_in_12["tx"] == 1 and b7_in_12["d_rows"] == expected_b2
        results["blocks"]["block_12"] = {
            "session_a_select": a12[0],
            "session_a_tx": a12[1][0]["tx"],
            "session_b_select": b12[0],
            "session_b_tx": b12[1][0]["tx"],
            "session_a_block7": {k: v for k, v in a7_in_12.items() if k != "raw_result_sets"},
            "session_b_block7": {k: v for k, v in b7_in_12.items() if k != "raw_result_sets"},
        }
        results["checks"]["concurrent_reads_no_blocking"] = True
        log(
            f"[Block 12] Concurrent tx reads on b=2 succeeded: "
            f"A tx={a7_in_12['tx']} us={a7_in_12['us']}, B tx={b7_in_12['tx']} us={b7_in_12['us']}"
        )

        # --- Block 13: Both COMMIT and verify @@TRANCOUNT == 0 ---
        a13 = exec_batch(con_a, "COMMIT; SELECT @@TRANCOUNT AS remaining;")[0][0]
        b13 = exec_batch(con_b, "COMMIT; SELECT @@TRANCOUNT AS remaining;")[0][0]
        assert a13["remaining"] == 0 and b13["remaining"] == 0
        results["blocks"]["block_13"] = {"session_a": a13, "session_b": b13}
        results["checks"]["final_trancount_zero"] = True
        results["status"] = "PASS"
        log(f"[Block 13] Both committed cleanly: A remaining={a13['remaining']}, B remaining={b13['remaining']}")

    finally:
        con_b.close()
        con_a.close()

    # Confirm global temp tables disappeared after both sessions closed
    con_chk = open_session(server, database)
    try:
        rem = exec_batch(
            con_chk,
            f"SELECT OBJECT_ID('tempdb..##{tag}_S') AS s_obj, OBJECT_ID('tempdb..##{tag}_B') AS b_obj;",
        )[0][0]
        assert rem["s_obj"] is None and rem["b_obj"] is None
        results["checks"]["global_temp_tables_cleaned"] = True
        log(f"[Cleanup] Verified global temp tables ##{tag}_* automatically released.")
    finally:
        con_chk.close()

    (out_dir / "06_transactions_results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "06_transactions_raw.txt").write_text(
        "\n".join(log_lines) + "\n", encoding="utf-8"
    )
    print("PASS 06_transactions")


if __name__ == "__main__":
    main()
