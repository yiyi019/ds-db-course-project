import shlex
import subprocess
import sys
import shutil
import tempfile
import unittest
from lab_support import lab, smoke
from acceptance.run import audit_releases, audit_release, audit_index
from model import FORMAL_METHODS


class AcceptanceTests(unittest.TestCase):
    def test_audit_separates_current_archive_and_baseline(self):
        result=audit_releases()
        self.assertEqual(result['official_batch'],lab.prepare.FIVE_BATCH.name)
        self.assertEqual(result['historical_batch'],lab.prepare.DEFAULT_BATCH.name)
        self.assertEqual(result['official_files'],124)
        self.assertEqual(result['historical_files'],55)
        self.assertEqual(lab.ROOT/result['baseline'],lab.prepare.result_source(baseline=True))
        self.assertRaises(ValueError,audit_release,lab.HISTORICAL,FORMAL_METHODS)
        self.assertRaises(ValueError,audit_index,lab.CURRENT/'lab/D1')

    def test_command_replay_from_nested_directory(self):
        with tempfile.TemporaryDirectory(prefix='复现 路径 ') as td:
            folder=lab.Path(td)/'nested'/'M1'
            shutil.copytree(smoke('M1'),folder)
            args=lab.command_args('M2','smoke',{'M1':folder})
            output=folder.parent/'M2'
            subprocess.run([sys.executable,*args[1:],'--output',str(output)],
                           cwd=lab.ROOT,check=True,capture_output=True)
            meta=lab.verify(output,'M2','smoke')
            self.assertEqual(shlex.split(meta['command']),args)
            self.assertEqual(meta['argv'],args)
            self.assertEqual((lab.ROOT/meta['inputs']['M1']['path']).resolve(),folder.resolve())
            copy=output.parent/'new'
            subprocess.run([sys.executable,*shlex.split(meta['command'])[1:],'--output',str(copy)],
                           cwd=lab.ROOT,check=True,capture_output=True)
            self.assertEqual(lab.verify(copy,'M2','smoke')['inputs'],meta['inputs'])

    def test_only_source_hashes_ignore_crlf(self):
        with tempfile.TemporaryDirectory() as td:
            f=lab.Path(td)/'复算.py'
            f.write_bytes(b'x=1\ny=2\n')
            raw=lab.sha(f)
            self.assertEqual(lab.source_sha(f),raw)
            f.write_bytes(b'x=1\r\ny=2\r\n')
            self.assertEqual(lab.source_sha(f),raw)
            self.assertNotEqual(lab.sha(f),raw)
            f.write_bytes(b'x=1\r\ny=3\r\n')
            self.assertNotEqual(lab.source_sha(f),raw)
            saved=lab.Path(td)/'copy'
            shutil.copytree(smoke('D1'),saved)
            file=saved/'raw.csv'
            file.write_bytes(file.read_bytes().replace(b'\r\n',b'\n'))
            with self.assertRaisesRegex(ValueError,'raw.csv'):
                lab.verify(saved)

    def test_recalculate_and_tamper(self):
        q=smoke("Q")
        rows=lab.read(q/"raw.csv")
        self.assertEqual({r["task"] for r in rows},set(lab.MODULES)-{"Q"})
        self.assertTrue(all(r["tamper"]=="REJECTED" and int(r["groups"])>0 for r in rows))

    def test_fail_closed(self):
        src=smoke("D1")
        with self.assertRaises(ValueError):
            lab.verify(src,mode="full")
        with self.assertRaises(FileExistsError):
            with lab.prepare.staged_output(src):
                self.fail("overwriting a published result")
        with tempfile.TemporaryDirectory() as td:
            copy=lab.Path(td)/"copy"
            shutil.copytree(src,copy)
            (copy/"extra.csv").write_text("unexpected")
            with self.assertRaises(ValueError):
                lab.verify(copy)
