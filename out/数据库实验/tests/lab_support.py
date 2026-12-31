import atexit
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"experiments"))
import labcore as lab
import suite

sandbox=tempfile.TemporaryDirectory(prefix="lab_smoke_")
atexit.register(sandbox.cleanup)
outputs={}


def smoke(task):
    return suite.execute(task,"smoke",outputs,sandbox.name)
