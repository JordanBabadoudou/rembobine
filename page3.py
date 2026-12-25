import os,shutil,sqlite3,subprocess,sys,tempfile,time
from pathlib import Path
prog=str(Path(sys.argv[1]).resolve())
with tempfile.TemporaryDirectory() as t:
    b=Path(t).resolve(); d=b/"Documents"; d.mkdir(); dep=b/"depot"
    env={**os.environ,"HOME":str(b),"REMBOBINE_DEPOT":str(dep),"REMBOBINE_LANGUE":"fr","PYTHONUNBUFFERED":"1"}
    def etat():
        try:
            c=sqlite3.connect(dep/"journal.db",timeout=5)
            try: return {x[0] for x in c.execute("SELECT chemin FROM etat")}
            finally: c.close()
        except sqlite3.Error as e: return {"!"+str(e)}
    for i in range(40): (d/f"fichier {i}.txt").write_text(str(i))
    p=subprocess.Popen([sys.executable,prog,"surveiller",str(d)],env=env,stdout=-3,stderr=-3)
    while len([x for x in etat() if x[0]!="!"])<40: time.sleep(.2)
    time.sleep(1); p.kill(); p.wait()
    subprocess.run([sys.executable,"-c","import rembobine as R; db=R.ouvrir(); R.sauver_journal(db); db.close()"],env=env,cwd=Path(prog).parent,check=True)
    for r in ("journal.db-wal","journal.db-shm"): (dep/r).unlink(missing_ok=True)
    shutil.copytree(dep,b/"propre")
    for essai in range(10):
        n=3 if essai<7 else essai
        shutil.rmtree(dep); shutil.copytree(b/"propre",dep)
        with open(dep/"journal.db","r+b") as f: f.seek(n*4096); f.write(b"\xa5"*4096)
        nv=d/f"nouveau {essai}.txt"; nv.write_text("x"); log=open(b/"log","w+"); t0=time.time()
        p=subprocess.Popen([sys.executable,prog,"surveiller",str(d)],env=env,stdout=log,stderr=log)
        vu=None
        while time.time()-t0<40 and vu is None:
            time.sleep(.2); e=etat()
            if nv.name in e: vu=round(time.time()-t0,1)
        code=p.poll(); p.kill(); p.wait(); log.seek(0); nv.unlink()
        print("page",n,"vu",vu,"code",code,"sqlite",sqlite3.sqlite_version,"|",log.read()[-700:].replace("\n"," / ") if vu is None or vu>8 else "",flush=True)
