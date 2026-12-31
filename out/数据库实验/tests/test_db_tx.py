import sqlite3
import unittest
from lab_support import lab, smoke


class TransactionTests(unittest.TestCase):
    def test_timeout_and_recovery(self):
        events=lab.read(smoke("D2")/"raw.csv")
        for journal in ("WAL","DELETE"):
            rr=[r for r in events if r["journal"]==journal]
            self.assertEqual({r["scenario"] for r in rr if r["phase"]=="cleanup"},{"header","model","partial"})
            self.assertEqual({int(r["error_code"]) for r in rr if r["phase"]=="busy"},{sqlite3.SQLITE_BUSY})
            self.assertEqual({(r["scenario"],r["observed"]) for r in rr if r["phase"]=="write5" and r["session"]=="B"},
                             {("conditional","0"),("overwrite","1")})
            self.assertTrue(all(r["status"]=="PASS" for r in rr))
            self.assertEqual(rr[-1]["transaction_A"]+rr[-1]["transaction_B"],"00")
