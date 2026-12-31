"""复核已脱敏的 Windows 实测，任何平台均可离线运行。"""
from pathlib import Path
import json
import shutil
import tempfile
import unittest

from lab_support import lab, suite
from lab_export import windows
from lab_export.run import WEB_RELEASE, P1_RELEASE
from acceptance.run import web_audit
import database_page


class WindowsTests(unittest.TestCase):
    f1 = lab.LAB_RELEASE / "lab/F1"
    source = windows.RECORD

    def test_live_evidence_and_offline_validation_are_distinct(self):
        result = windows.verify(self.f1)
        self.assertEqual(result["database"]["scores_recomputed"], 188600)
        self.assertEqual(result["benchmark"]["reads"]["b_u1"], [1958,6])
        self.assertEqual(result["benchmark"]["writes"]["append"], [390.632,692.5455])
        self.assertEqual([(p["before"],p["after"]) for p in result["plans"]], [(189,5),(249,6),(195,8)])
        self.assertEqual(result["tx"]["faults"], 3)
        self.assertEqual(len(result["case2"]), 10)
        q = lab.load(WEB_RELEASE/"lab/Q/checks.json")
        self.assertEqual(q["windows"], "PASS")
        self.assertIs(q["windows_live_run"], False)
        self.assertEqual(q["windows_sha256"], result["digest"])
        self.assertEqual(q["windows_archive"], self.source.name)
        self.assertIn('case 2 only', q["windows_scope"])
        self.assertIn('BLOCKED',lab.load(P1_RELEASE/"lab/Q/checks.json")["windows"])
        self.assertEqual(lab.load(P1_RELEASE/"verification.json")["outputs"],
                         {p.relative_to(P1_RELEASE).as_posix():lab.sha(p)
                          for p in (P1_RELEASE/"lab").rglob("*") if p.is_file() and p.name!='.DS_Store'})

    def test_evidence_missing_or_changed(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)/"copy"
            shutil.copytree(self.source,folder)
            for name in windows.FILES:
                with self.subTest(name=name):
                    file = folder/name
                    raw = file.read_bytes()
                    file.write_bytes(raw+b" ")
                    self.assertRaisesRegex(ValueError,"摘要",windows.verify,self.f1,folder)
                    file.unlink()
                    self.assertRaisesRegex(ValueError,"缺失",windows.verify,self.f1,folder)
                    file.write_bytes(raw)

    def test_reject_changed_raw_measurements_and_summary(self):
        report = lab.load(self.source/"summary.json")
        index = report["step2_05_index_rw"]
        data = (self.source/"05_index_rw_raw.txt").read_text(encoding="utf-8-sig").splitlines()
        index["reads"]["b_u1"]["indexed_0"]["logical_reads"]["median"] += 1
        self.assertRaisesRegex(ValueError,"复算",windows.benchmark,data,index,index["seed_info"]["seed_run"])
        data = (self.source/"04_latest_index_5m_plans.txt").read_text(encoding="utf-8-sig").splitlines()
        self.assertRaisesRegex(ValueError,"数量",windows.plans,data[14:],report["step5_04_latest_index_plans"],0)
        tx = lab.load(self.source/"06_transactions_results.json")
        tx["blocks"]["blocks_9_10"][-1]["block10_a"]["d2_rows"] = 1
        self.assertRaisesRegex(ValueError,"残留",windows.transactions,tx,report["step4_06_transactions"])
        data = (self.source/"07_filtered_topk_raw.txt").read_text(encoding="utf-8-sig").splitlines()
        self.assertRaisesRegex(ValueError,"榜单",windows.filtered,data[:-1],report["step3_07_filtered_topk"],self.f1)

    def test_reject_mixed_database_and_web_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)/"stage3"
            shutil.copytree(self.source/"stage3_5m",folder)
            rows = lab.read(folder/"batches.csv")
            rows[0]["run_id"] = rows[-1]["run_id"]
            lab.save(folder/"batches.csv",rows)
            self.assertRaisesRegex(ValueError,"明细",windows.batches,folder,lab.load(folder/"database.json"))
            w = Path(td)/"W"
            shutil.copytree(WEB_RELEASE/"lab/W",w)
            inputs = {t:lab.LAB_RELEASE/"lab"/t for t in suite.MEASURED}
            inputs["W"] = w
            file = w/"snapshot.js"
            raw = file.read_text(encoding="utf8")
            for token in ('"readback_rows":377200','"readback":301760'):
                with self.subTest(token=token):
                    self.assertIn(token,raw)
                    file.write_text(raw.replace(token,token+'1'),encoding="utf8")
                    self.assertRaisesRegex(ValueError,"错配",web_audit,inputs)

    def test_database_downloads_match_original_bytes(self):
        data = json.loads(database_page.snapshot().split(" = ",1)[1].strip()[:-1])
        for body,name in zip(data["windows"]["downloads"],("database.json","batches.csv"),strict=True):
            self.assertEqual(body.encode("utf8"),(self.source/"stage3_5m"/name).read_bytes())
