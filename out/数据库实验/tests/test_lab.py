import shutil
import subprocess
import unittest
from lab_support import lab, smoke
from lab_export.run import lineage


class OfflineTests(unittest.TestCase):
    def test_missing_inputs_and_trace(self):
        with self.assertRaises(ValueError):
            lineage({"M1":smoke("M1")},"smoke")
        p=smoke("W")
        self.assertEqual(lab.read(p/"summary.csv")[0]["steps"],"29")
        self.assertEqual(lab.load(p/"checks.json")["snapshot"],lab.sha(p/"snapshot.js"))

    def test_installed_snapshot_browser(self):
        if not shutil.which("node") or subprocess.run(["node","-e","require.resolve('playwright')"],
                cwd=lab.ROOT/"tests",capture_output=True).returncode:
            self.skipTest("需要已安装的 Node 和 Playwright")
        subprocess.run(["node","tests/lab.cjs"],cwd=lab.ROOT,check=True,timeout=90,input=b"{}")
