# ---------------------------------------------------------------- examen du dossier

def ignore(chemin):
    return any(fnmatch.fnmatchcase(m, i) for m in chemin.split("/") for i in IGNORES)


def vraiment_supprime(dossier):
    """Dossier absent : supprimé, ou disque débranché ? On regarde si son disque est encore là."""
    p = Path(dossier["chemin"])
    while not p.exists():
        if p == p.parent:
            return False
        p = p.parent
    return dossier["dev"] is not None and str(p.stat().st_dev) == dossier["dev"]


def parcourir(racine):
    """Renvoie ({chemin relatif: stat}, {chemins ou dossiers illisibles})."""
    fichiers, illisibles = {}, set()

    def rel(p):
        return Path(p).relative_to(racine).as_posix()

    for base, sous, noms in os.walk(racine, onerror=lambda e: illisibles.add(rel(e.filename))):
        sous[:] = [n for n in sous if not ignore(n)]
        for n in noms:
            if ignore(n):
                continue
            p = os.path.join(base, n)
            r = rel(p)
            try:
                r.encode("utf-8")
                s = os.lstat(p)
            except FileNotFoundError:
                continue
            except (OSError, UnicodeEncodeError):
                illisibles.add(r)
                continue
            if stat.S_ISREG(s.st_mode):     # les liens symboliques ne sont pas suivis
                fichiers[r] = s
    return fichiers, illisibles


def sous(chemin, ensemble):
    if "." in ensemble or chemin in ensemble:
        return True
    return any(chemin.startswith(d + "/") for d in ensemble)


SANS_PLACE = {}                 # dossier -> fichiers qui attendent de la place pour être copiés


def examiner(db, dossier, complet=False, absent_ok=False, session=None):
    """Compare le disque au dernier état connu et note les différences.
    Renvoie (changements, fichiers qu'on n'a pas pu lire)."""
    racine = Path(dossier["chemin"])
    if racine.is_dir():
        dev = str(racine.stat().st_dev)
        if dossier["dev"] != dev:
            db.execute("UPDATE dossiers SET dev=? WHERE id=?", (dev, dossier["id"]))
        disque, illisibles = parcourir(racine)
        if not racine.is_dir():
            disque, illisibles = {}, {"."}  # disparu pendant l'examen : décidé au prochain passage
    elif absent_ok or vraiment_supprime(dossier):
        disque, illisibles = {}, set()
    else:
        raise Erreur(f"Le dossier n'est plus là : {racine} (disque débranché ?)")
    d = dossier["id"]
    trouves, sans_place = [], set()
    with Transaction(db):
        connus = {l["chemin"]: l for l in db.execute("SELECT * FROM etat WHERE dossier=?", (d,))}
        for r in [r for r in connus if ignore(r)]:
            db.execute("DELETE FROM etat WHERE dossier=? AND chemin=?", (d, connus.pop(r)["chemin"]))
        premier = not connus and not db.execute(
            "SELECT 1 FROM changements WHERE dossier=? LIMIT 1", (d,)).fetchone()
        premier = premier and not db.execute(
            "SELECT 1 FROM sessions WHERE dossier=? AND genre='depart'", (d,)).fetchone()
        for r, s in disque.items():
            c = connus.get(r)
            if c and not complet and (c["taille"], c["mtime"], c["ctime"]) == signature(s):
                continue
            try:
                res = copier(racine / r)
            except FileNotFoundError:
                continue                    # disparu entre-temps : vu au prochain passage
            except DisquePlein:
                if premier:
                    raise                   # une copie de départ incomplète tromperait
                sans_place.add(r)           # les autres fichiers, et les suppressions, sont notés quand même
                res = None
            except OSError as e:
                if e.errno == 28:
                    if premier:
                        raise DisquePlein(PLEIN)
                    sans_place.add(r)
                res = None
            if res is None:
                illisibles.add(r)
                continue
            h, s2 = res
            db.execute("REPLACE INTO etat VALUES(?,?,?,?,?,?,?)",
                       (d, r, h, *signature(s2), stat.S_IMODE(s2.st_mode)))
            db.execute("INSERT OR IGNORE INTO dates VALUES(?,?,?,?)", (d, r, h, s2.st_mtime_ns))
            if not c or c["hash"] != h:
                trouves.append((r, c["hash"] if c else None, h, c["mode"] if c else None))
        for r, c in connus.items():
            if r not in disque and not sous(r, illisibles):
                db.execute("DELETE FROM etat WHERE dossier=? AND chemin=?", (d, r))
                trouves.append((r, c["hash"], None, c["mode"]))
        if premier:
            SANS_PLACE[d] = set()
            t = time.time()
            sid = nouvelle_session(db, dossier, "depart", f"copie de départ ({len(trouves)} fichiers)")
            db.execute("UPDATE sessions SET fin=? WHERE id=?", (t, sid))
            return [], illisibles
        if trouves:
            sid = session or session_courante(db, dossier, trouves)
            t = time.time()
            db.executemany("INSERT INTO changements(dossier,session,quand,chemin,avant,apres,mode_avant)"
                           " VALUES(?,?,?,?,?,?,?)", [(d, sid, t, *x) for x in trouves])
            reperer_deplacements(db, d, t)
    SANS_PLACE[d] = sans_place
    if sans_place != {l[0] for l in db.execute("SELECT chemin FROM sans_copie WHERE dossier=?", (d,))}:
        with Transaction(db):
            db.execute("DELETE FROM sans_copie WHERE dossier=?", (d,))
            db.executemany("INSERT INTO sans_copie VALUES(?,?)", [(d, r) for r in sans_place])
    return trouves, illisibles


def reperer_deplacements(db, d, t):
    """Un fichier disparu ici et apparu là avec le même contenu a été déplacé, pas supprimé."""
    vide = hashlib.sha256().hexdigest()
    recents = db.execute("SELECT * FROM changements WHERE dossier=? AND quand>? ORDER BY id", (d, t - 10)).fetchall()
    pris = {c["deplace"] for c in recents if c["deplace"]}
    nouveaux = {}
    for c in recents:
        if c["avant"] is None and c["chemin"] not in pris:
            nouveaux.setdefault(c["apres"], []).append(c["chemin"])
    presents = {l[0] for l in db.execute("SELECT chemin FROM etat WHERE dossier=?", (d,))} if nouveaux else set()
    for c in recents:
        if c["apres"] is not None or c["deplace"] or c["avant"] not in nouveaux:
            continue
        nom = c["chemin"].rsplit("/", 1)[-1]
        l = [x for x in nouveaux[c["avant"]] if x in presents and x != c["chemin"]]
        memes = [x for x in l if x.rsplit("/", 1)[-1] == nom]
        vers = (memes or ([] if c["avant"] == vide else l) or [None])[0]
        if vers:
            nouveaux[c["avant"]].remove(vers)
            db.execute("UPDATE changements SET deplace=? WHERE id=?", (vers, c["id"]))


def deplaces(db, sid, res):
    """{ancien chemin: nouveau} pour les déplacements encore vrais à la fin de la session."""
    return {c["chemin"]: c["deplace"] for c in db.execute(
        "SELECT chemin,deplace FROM changements WHERE session=? AND deplace IS NOT NULL", (sid,))
        if res[c["chemin"]][0] is not None and res[c["chemin"]][1] is None
        and res.get(c["deplace"], [1])[0] is None and res[c["deplace"]][1] is not None}


def compter(db, sid):
    res = resume_session(db, sid)
    dep = deplaces(db, sid, res)
    n = {"modifié": 0, "créé": 0, "supprimé": 0, "déplacé": len(dep)}
    for r, (a, b, _) in res.items():
        if a != b and r not in dep and r not in dep.values():
            n[verbe(a, b)] += 1
    return n


def verbe(avant, apres):
    return "créé" if avant is None else "supprimé" if apres is None else "modifié"


def annoncer(trouves):
    for r, a, b, _ in trouves[:15]:
        dit(f"  {heure(time.time(), '%H:%M:%S')}  {tr(verbe(a, b)):9} {r}")
    if len(trouves) > 15:
        dit(f"  ... et {len(trouves) - 15} autres")
    n = sum(1 for x in trouves if x[2] is None)
    if n >= ALERTE:
        dit(f"  ⚠ {n} fichiers supprimés d'un coup. Pour annuler : liste, puis annuler SESSION")


