import os,sqlite3,subprocess,sys,tempfile,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
prog=str(Path(sys.argv[1]).resolve())
def essai(delai):
    with tempfile.TemporaryDirectory() as t:
        b=Path(t).resolve(); d=b/"Documents"; d.mkdir(); dep=b/"depot"
        env={**os.environ,"HOME":str(b),"REMBOBINE_DEPOT":str(dep),"REMBOBINE_LANGUE":"fr"}
        def etat():
            try:
                c=sqlite3.connect(f"file:{dep/'journal.db'}?mode=ro",uri=True,timeout=5)
                try: return {x[0] for x in c.execute("SELECT chemin FROM etat")}
                finally: c.close()
            except sqlite3.Error: return set()
        def att(n,s):
            t0=time.time()
            while time.time()-t0<s:
                if n in etat(): return round(time.time()-t0,1)
                time.sleep(.2)
        (d/"a.txt").write_text("a")
        p=subprocess.Popen([sys.executable,prog,"surveiller",str(d)],env=env,stdout=-3,stderr=-3)
        att("a.txt",20); time.sleep(2); p.kill(); p.wait()
        err=open(b/"err","w+")
        p=subprocess.Popen([sys.executable,prog,"fenetre","--sans-navigateur","--port","0"],env=env,stdout=-3,stderr=err)
        # delai compte depuis l'apparition de fenetre.json (juste avant le lancement de la surveillance), ou depuis le Popen si negatif
        if delai>=0:
            while not (dep/"fenetre.json").exists(): time.sleep(.002)
            time.sleep(delai)
        else: time.sleep(-delai)
        j=dep/"journal.db"
        with open(j,"r+b") as f: f.write(b"\xa5"*j.stat().st_size)
        (d/"apres.txt").write_text("x")
        v=att("apres.txt",18); vivant=p.poll() is None
        p.kill(); p.wait(); err.seek(0); e=err.read().strip().splitlines()
        return delai,v,vivant,[x for x in e if x.startswith(("Exception in","  File")) or "Error" in x][-4:]
with ThreadPoolExecutor(1) as ex:
    for r in ex.map(essai,[-2,-2,-2,-2,0,0,0,0,.05,.5,1,2]): print(*r,sep=" | ",flush=True)
