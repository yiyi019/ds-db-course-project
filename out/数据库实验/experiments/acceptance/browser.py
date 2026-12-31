"""Independent expected results for the file:// lab browser."""
import json
import os
import shutil
import subprocess

import labcore as lab
from lab_export.run import SITE_SNAPSHOT
from model import Recommender, ITEM, IUF, WEIGHTED, POPULAR


def expected(path):
    cases=lab.read(path/"cases.csv")
    scores=lab.read(path/"rankings.csv")
    scans={r["case"]:int(r["inspected"]) for r in lab.read(path/"raw.csv") if r["variant"]=="early"}
    fixed=[]
    for c in cases:
        picks=[[int(s["movie"]),int(s["votes"])] for s in scores if s["case"]==c["case"]]
        fixed.append(dict(counts=[int(c[k]) for k in ("catalog","matched","eligible","returned")],
                          picks=picks,scanned=scans[c["case"]]))
    # The extra guest is empty while computing neighbors. Its scores must not
    # change either the frozen population or the item-item similarity matrix.
    model=Recommender((x[:3] for x in lab.data()["u.data"]),shape=(944,1682),
                      aliases=lab.prepare.MOVIE_ALIASES)
    for iuf in (False,True):
        model.neighbors(iuf)
    def recommend(v):
        model.ratings[-1,[0,49]]=[1,v]
        model.seen_entities[-1]={1,50}
        return [[m for m,_ in model.recommend(method,L,5,user_id=944,weights="adaptive")[0][0]]
                for method,L in [(ITEM,10),(IUF,10),(WEIGHTED,10),(POPULAR,0)]]
    return dict(fixed=fixed,low=recommend(3),high=recommend(5))


def check(inputs,out,work):
    site=work/"site"
    site.mkdir()
    for name in ("index.html","lab.js","lab.css"):
        shutil.copyfile(lab.ROOT/"web/lab"/name,site/name)
    shutil.copyfile(inputs["W"]/"snapshot.js",site.parent/SITE_SNAPSHOT.name)
    photos=out/"previews"
    photos.mkdir()
    env=dict(os.environ,LAB_SITE=str(site),LAB_SHOTS=str(photos))
    result=subprocess.run(["node","tests/lab.cjs"],cwd=lab.ROOT,env=env,timeout=100,
                          input=json.dumps(expected(inputs["F1"])),text=True,stdout=subprocess.PIPE,check=True)
    (out/"browser.txt").write_text(result.stdout,encoding="utf8")
    return result.stdout.strip()
