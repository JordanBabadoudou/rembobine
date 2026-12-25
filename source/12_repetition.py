# ---------------------------------------------------------------- la répétition
#
# L'IA travaille sur une copie du dossier. L'utilisateur voit chaque changement, coche ce qu'il accepte,
# et seulement là ses vrais fichiers bougent. La copie est dans le dossier lui-même, pour que l'IA y ait accès ;
# « .nosync » évite qu'iCloud l'envoie, et la surveillance l'ignore.

def en_repetition(db, did):
    return reglage(db, f"repetition:{did}") == "1"


def cloner(racine, cible):
    """Copie presque instantanée sur un Mac récent (APFS), complète ailleurs."""
    noms = [n for n in os.listdir(racine) if n != REPET and n not in (".Trashes", ".Spotlight-V100", ".fseventsd")]
    cible.mkdir(parents=True)
    if os.name == "nt":
        for n in noms:
            s = racine / n
            (shutil.copytree if s.is_dir() and not s.is_symlink() else shutil.copy2)(s, cible / n, **({"symlinks": True} if s.is_dir() else {}))
        return
    formes = [["/bin/cp", "-cRp"], ["/bin/cp", "-Rp"]] if sys.platform == "darwin" else [["cp", "-a", "--reflink=auto"], ["cp", "-Rp"]]
    for i in range(0, len(noms), 200):
        lot = [str(racine / n) for n in noms[i:i + 200]]
        for f in formes:
            r = subprocess.run([*f, "--", *lot, str(cible)] if sys.platform != "darwin" else [*f, *lot, str(cible)], capture_output=True, text=True)
            if not r.returncode:
                break
            for x in lot:                       # reste d'un premier essai raté
                y = cible / os.path.basename(x)
                shutil.rmtree(y, ignore_errors=True) if y.is_dir() and not y.is_symlink() else y.unlink() if y.exists() or y.is_symlink() else None
        else:
            raise Erreur(f"Impossible de préparer la copie de travail : {r.stderr.strip()[:200]}")


def commencer_repetition(db, tid):
    t, d = trouver_tache(db, tid)
    racine = Path(d["chemin"])
    lignes = db.execute("SELECT chemin,hash,taille FROM etat WHERE dossier=?", (d["id"],)).fetchall()
    if shutil.disk_usage(racine).free - sum(l["taille"] for l in lignes) < RESERVE and sys.platform != "darwin":
        raise Erreur("Pas assez de place pour une copie de travail.")
    copie = racine / REPET / f"{tid}-{secrets.token_hex(2)}" / racine.name
    try:
        cloner(racine, copie)
    except BaseException:
        jeter_copie(copie)
        raise
    base = {}
    for l in lignes:
        try:
            s = os.lstat(copie / l["chemin"])
            base[l["chemin"]] = [l["hash"], s.st_size, s.st_mtime_ns]
        except OSError:
            pass
    # le vrai dossier n'est pas touché par cette tâche : ce que l'utilisateur y fait reste à lui
    db.execute("DELETE FROM sessions WHERE id=? AND id NOT IN (SELECT session FROM changements)", (t["session"],))
    db.execute("INSERT INTO repetitions(dossier,tache,copie,debut,statut,base) VALUES(?,?,?,?,'encours',?)",
               (d["id"], tid, str(copie), time.time(), json.dumps(base)))
    return copie


def jeter_copie(copie):
    """N'efface jamais autre chose qu'une copie de répétition."""
    c = Path(copie)
    if c.parent.parent.name != REPET or c.is_symlink() or c.parent.is_symlink() or c.parent.parent.is_symlink():
        return
    def forcer(f, p, _):
        try:
            os.chmod(p, stat.S_IRWXU)
            f(p)
        except OSError:
            pass
    shutil.rmtree(c.parent, onerror=forcer)
    try:
        c.parent.parent.rmdir()
    except OSError:
        pass


def repetition_de(db, tid):
    return db.execute("SELECT * FROM repetitions WHERE tache=?", (tid,)).fetchone()


def changes_copie(rep):
    """{chemin: stat ou None} de ce qui n'est plus comme au début de la copie."""
    base, copie = json.loads(rep["base"]), Path(rep["copie"])
    if not copie.is_dir():
        raise Erreur("La copie de travail n'est plus là.")
    disque, ill = parcourir(copie)
    out = {r: s for r, s in disque.items() if r not in base or [s.st_size, s.st_mtime_ns] != base[r][1:]}
    out.update({r: None for r in base if r not in disque and not sous(r, ill)})
    return out, base, ill


def evaluer_repetition(db, rep):
    t, d = trouver_tache(db, rep["tache"])
    if rep["statut"] in ("appliquee", "jetee"):
        return None
    chg, base, ill = changes_copie(rep)
    touches, copie = {}, Path(rep["copie"])
    for r, s in chg.items():
        a, h, mode = base[r][0] if r in base else None, None, None
        if s:
            x = copier(copie / r)
            if x is None:
                ill.add(r)
                continue
            h, mode = x[0], stat.S_IMODE(x[1].st_mode)
        if a != h:
            touches[r] = [a, h, mode]
    bons, mauvais = juger(db, d, touches, json.loads(t["permis"]))
    statut = "attente" if touches else "illisible" if ill else "rien"
    parti = {v[0]: r for r, v in touches.items() if v[1] is None}
    with Transaction(db):
        db.execute("DELETE FROM rep_fichiers WHERE repetition=?", (rep["id"],))
        db.executemany("INSERT INTO rep_fichiers VALUES(?,?,?,?,?,?)", [
            (rep["id"], r, a, b, m, parti.pop(b, None) if a is None else None) for r, (a, b, m) in sorted(touches.items())])
        db.execute("UPDATE repetitions SET statut=? WHERE id=?", ("attente" if touches else "encours", rep["id"]))
        db.execute("UPDATE taches SET statut=?,verifie=?,jusqua=?,rapport=? WHERE id=?",
                   (statut, time.time(), dernier_id(db, d["id"]), json.dumps({"bons": bons[:5000], "mauvais": mauvais[:200], "nb": [len(bons), len(mauvais)]}), t["id"]))
    return {"statut": statut, "bons": bons, "mauvais": mauvais, "ailleurs": [], "illisibles": sorted(ill), "touches": touches}


def rapport_repetition(db, rep, ev):
    tid = rep["tache"]
    if ev is None:
        r = json.loads(rep["resultat"] or "{}")
        if rep["statut"] == "jetee":
            return f"REFUSÉ. L'utilisateur n'a rien gardé de la tâche {tid}. Ses fichiers n'ont pas changé."
        l = [f"ACCEPTÉ. L'utilisateur a décidé pour la tâche {tid} :"]
        l += [f"  - {x} : gardé" for x in r.get("gardes", [])[:40]] + [f"  - {x} : en partie" for x in r.get("partiels", [])[:40]] + [f"  - {x} : refusé" for x in r.get("refuses", [])[:40]]
        return "\n".join(l)
    if ev["statut"] == "rien":
        return f"RIEN N'A CHANGÉ dans la copie de la tâche {tid}. Travaille dans : {rep['copie']}"
    if ev["statut"] == "illisible":
        return rapport(ev, tid)
    r = rapport({**ev, "statut": "depassement" if ev["mauvais"] else "verifie"}, tid).split("\n")
    tete = ("Tu peux appeler corriger pour enlever de la copie ce qui n'est pas permis." if ev["mauvais"] else "Tout ce qui a changé était permis.")
    return "\n".join([f"RÉPÉTITION PRÊTE. Tâche {tid} : les vrais fichiers n'ont PAS changé.", tete,
                      "Dis à l'utilisateur d'ouvrir Rembobine, onglet Contrôle des IA, pour accepter ou refuser. Ne dis pas que c'est fait."]
                     + ["Pas permis :"] * bool(ev["mauvais"]) + [x for x in r[1:] if not x.startswith("Si c'est toi")])


def corriger_repetition(db, rep, ids=None):
    """Enlève de la copie ce qui n'est pas permis."""
    ev = evaluer_repetition(db, rep)
    if ev is None:
        raise Erreur("L'utilisateur a déjà décidé pour cette répétition.")
    copie, rates = Path(rep["copie"]), []
    vises = [e for e in ev["mauvais"] if not ids or e["id"] in ids]
    for r in dict.fromkeys(e["fichier"] for e in vises):
        a, b, _ = ev["touches"][r]
        es, cible = [e for e in vises if e["fichier"] == r], copie / r
        try:
            if any(e["cle"] is None for e in es):
                h = a
            else:
                h = defaire(r, a, b, b, [e["cle"] for e in es])
            if h is None:
                cible.unlink()
            else:
                cible.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(copie_saine(db, h), cible)
        except (Erreur, OSError, ValueError) as e:
            rates.append(f"{r} : correction précise impossible ({e}). Rien n'a été touché dans ce fichier.")
    return evaluer_repetition(db, rep), rates


def partiel(nom, a, b, acceptes):
    """Le fichier d'avant, avec seulement les changements acceptés."""
    if genre_de(nom) == "xlsx":                 # on repart de l'original : graphiques et mise en forme restent les siens
        ks = [tuple(k) for k in acceptes]
        h = ranger(transplanter(a, b, ks))
        if {k for k, *_ in ecarts_xlsx(lire_classeur(objet(a)), lire_classeur(objet(h)))} != set(ks):
            raise Erreur("Le résultat ne correspond pas à ce qui était prévu. Rien n'a été touché.")
        return h
    tous = [x["cle"] for x in comparer(nom, a, b)["changements"] if x["cle"]]
    return defaire(nom, a, b, b, [k for k in tous if k not in acceptes])


def accepter_repetition(db, rid, choix):
    """choix = {chemin: vrai, ou la liste des changements acceptés}. Le reste est refusé. Annulable ensuite comme le reste."""
    rep = db.execute("SELECT * FROM repetitions WHERE id=?", (int(rid),)).fetchone()
    if not rep or rep["statut"] != "attente":
        raise Erreur("Cette répétition n'attend plus de réponse.")
    t, d = trouver_tache(db, rep["tache"])
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    etat, non, plan = etat_actuel(db, d), interdits(db, d["id"]), {}
    fs = db.execute("SELECT * FROM rep_fichiers WHERE repetition=?", (rep["id"],)).fetchall()
    gardes, partiels, refuses, conflits = [], [], [], {}
    liens = {f["vient"]: f["chemin"] for f in fs if f["vient"]}
    for f in fs:
        r, a, b, c = f["chemin"], f["avant"], f["apres"], etat.get(f["chemin"])
        ch = choix.get(liens.get(r, r), False)
        if not ch:
            refuses.append(r)
            continue
        try:
            if sous(r, non):
                raise Erreur("intouchable pour les IA")
            v = b
            if ch is not True:
                tous = [x["cle"] for x in comparer(r, a, b)["changements"]]
                if any(k not in tous for k in ch):
                    raise Erreur("Ce changement n'existe pas.")
                if len(ch) < len(tous):
                    v = partiel(r, a, b, ch)
            if c == v:
                pass
            elif c == a:
                plan[r] = (v, f["mode"])
            elif a and v and c:                 # tu as aussi changé ce fichier pendant ce temps : on garde les deux
                inv = comparer(r, v, a)["changements"]
                if not inv or any(not x["cle"] or x["etat"] == "fixe" for x in inv):
                    raise Erreur("tu as changé ce fichier pendant la répétition")
                plan[r] = (defaire(r, v, a, c, [x["cle"] for x in inv]), f["mode"])
            else:
                raise Erreur("tu as changé ce fichier pendant la répétition")
            (gardes if v == b else partiels).append(r)
        except (Erreur, ValueError, KeyError, zipfile.BadZipFile) as e:
            conflits[r] = str(e)
    if plan:
        restaurer(db, d, plan, "travail accepté", ill)
        sid = db.execute("SELECT max(id) FROM sessions WHERE dossier=?", (d["id"],)).fetchone()[0]
        db.execute("UPDATE sessions SET genre='ia',nom=?,fin=? WHERE id=?", (t["vraie"] or t["demande"], time.time(), sid))
        db.execute("UPDATE taches SET session=? WHERE id=?", (sid, t["id"]))
        etat = etat_actuel(db, d)
        for r, (h, _) in plan.items():          # un fichier ouvert ailleurs a pu refuser l'écriture
            if etat.get(r) != h:
                conflits[r] = "ce fichier n'a pas pu être écrit"
                [l.remove(r) for l in (gardes, partiels) if r in l]
    vieux = json.loads(rep["resultat"] or "{}")
    res = {k: vieux.get(k, []) + v for k, v in (("gardes", gardes), ("partiels", partiels), ("refuses", refuses))}
    if conflits:
        db.execute("DELETE FROM rep_fichiers WHERE repetition=? AND chemin NOT IN (%s)" % ",".join("?" * len(conflits)), (rep["id"], *conflits))
        db.execute("UPDATE repetitions SET resultat=? WHERE id=?", (json.dumps(res), rep["id"]))
    else:
        finir_repetition(db, rep, "appliquee" if res["gardes"] or res["partiels"] else "jetee", res)
    return len(gardes) + len(partiels), conflits


def finir_repetition(db, rep, statut, res=None):
    db.execute("UPDATE repetitions SET statut=?,resultat=?,base='{}' WHERE id=?", (statut, json.dumps(res or {}), rep["id"]))
    db.execute("DELETE FROM rep_fichiers WHERE repetition=?", (rep["id"],))
    db.execute("UPDATE taches SET statut=? WHERE id=?", ("accepte" if statut == "appliquee" else "refuse", rep["tache"]))
    jeter_copie(rep["copie"])


VUES_REP = {}


def voir_repetition(db, rep):
    t, _ = trouver_tache(db, rep["tache"])
    rap, out = json.loads(t["rapport"] or "{}"), []
    droits = {}
    for x in ("bons", "mauvais"):
        for e in rap.get(x, []):
            droits.setdefault(e["fichier"], {})[json.dumps(e["cle"])] = e["permis"]
    fs = db.execute("SELECT * FROM rep_fichiers WHERE repetition=? ORDER BY chemin", (rep["id"],)).fetchall()
    partis = {f["vient"] for f in fs if f["vient"]}
    for f in fs:
        if f["chemin"] in partis:
            continue
        r, a, b = f["chemin"], f["avant"], f["apres"]
        dr = droits.get(r, {})
        tout = dr.get("null")
        x = {"chemin": r, "verbe": "déplacé" if f["vient"] else verbe(a, b), "vient": f["vient"], "compare": bool(a and b), "changements": [], "permis": bool(dr) and all(dr.values())}
        if a and b and len(out) < 60:
            k = (r, a, b, LANGUE)
            if k not in VUES_REP:
                if len(VUES_REP) > 500:
                    VUES_REP.clear()
                v = comparer(r, a, b)
                VUES_REP[k] = ([{"cle": y["cle"], "phrase": y["phrase"]} for y in v["changements"]] if v["changements"] and all(
                    y["cle"] and y["etat"] != "fixe" for y in v["changements"]) and len(v["changements"]) <= 80 else [], v["phrases"][:6])
            cs, x["phrases"] = VUES_REP[k]
            x["changements"] = [{**y, "permis": tout if tout is not None else dr.get(json.dumps(y["cle"]), False)} for y in cs]
        out.append(x)
    return {"id": rep["id"], "demande": t["vraie"] or t["demande"], "debut": rep["debut"], "fichiers": out[:300], "total": len(out)}


def api_repetition(db, q):
    if "mode" in q:
        d = dossier_no(db, q)
        regler(db, f"repetition:{d['id']}", "1" if q["mode"] else "0")
        return {"messages": ["Les IA travailleront sur une copie. Rien ne changera sans ton accord." if q["mode"] else "Les IA travaillent de nouveau directement dans ce dossier."]}
    rep = db.execute("SELECT * FROM repetitions WHERE id=?", (int(q["id"]),)).fetchone()
    if not rep:
        raise Erreur("Cette répétition n'attend plus de réponse.")
    if q.get("refuser"):
        if rep["statut"] not in ("attente", "encours"):
            raise Erreur("Cette répétition n'attend plus de réponse.")
        finir_repetition(db, rep, "jetee")
        return {"messages": ["Tout est refusé. Tes fichiers n'ont pas bougé."]}
    global dit
    vrai, dit = dit, lambda *x: None
    try:
        n, conflits = accepter_repetition(db, rep["id"], q["choix"])
    finally:
        dit = vrai
    return {"messages": ([f"{n} fichier(s) mis à jour. Tu peux encore annuler dans l'historique."] if n else ["Rien n'a été changé."]) + [f"⚠ {r} : {m}" for r, m in conflits.items()], "attention": bool(conflits)}


def cmd_repetition(db, a):
    if a.dossier:
        d = trouver_dossier(db, a.dossier)
        if a.choix:
            dit(api_repetition(db, {"dossier": d["id"], "mode": a.choix == "oui"})["messages"][0])
    for d in db.execute("SELECT * FROM dossiers").fetchall():
        dit(f"{d['chemin']}" + ("  " + tr("(répétition)") if en_repetition(db, d["id"]) else ""))
        for rep in db.execute("SELECT * FROM repetitions WHERE dossier=? AND statut='attente'", (d["id"],)).fetchall():
            v = voir_repetition(db, rep)
            dit(f"  {v['id']:>4}  {v['demande'][:90]}")
            for f in v["fichiers"][:40]:
                dit(f"        {tr(f['verbe']):9} {f['chemin']}" + ("" if f["permis"] else "  ⚠ " + tr("pas dans la demande")))
                for p in f.get("phrases", [])[:6]:
                    dit(f"            {tr(p)}")
    dit("Pour décider : accepter NUMERO, ou refuser NUMERO")


def cmd_accepter(db, a):
    rep = db.execute("SELECT * FROM repetitions WHERE id=? AND statut='attente'", (a.numero,)).fetchone()
    if not rep:
        raise Erreur("Cette répétition n'attend plus de réponse.")
    v = voir_repetition(db, rep)
    choix = {f["chemin"]: True if a.tout or f["permis"] else [c["cle"] for c in f["changements"] if c["permis"]] for f in v["fichiers"]}
    if not a.oui and not oui("Accepter tout, même ce qui n'était pas dans la demande ? (o/n) " if a.tout else "Accepter ce qui était dans la demande ? (o/n) "):
        return 1
    n, conflits = accepter_repetition(db, rep["id"], choix)
    for r, m in conflits.items():
        dit(f"  ⚠ {r} : {m}")
    return 1 if conflits else 0


def cmd_refuser(db, a):
    dit(api_repetition(db, {"id": a.numero, "refuser": True})["messages"][0])


def outil(_, nom, a):
    """L'IA garde ce programme ouvert des jours : le journal est rouvert à chaque appel, et réparé au besoin."""
    db = ouvrir()
    try:
        return faire_outil(db, nom, a)
    except sqlite3.DatabaseError as e:
        if not est_abime(e):
            raise
        db = rouvrir(db)
        raise Erreur("Le journal de Rembobine était abîmé. Il vient d'être réparé : recommence avec commencer.")
    finally:
        db.close()


def faire_outil(db, nom, a):
    if nom == "commencer":
        if not str(a.get("demande", "")).strip() or not a.get("permis"):
            raise Erreur("Il faut la demande et au moins un permis.")
        t = commencer(db, a["dossier"], str(a["demande"]).strip(), list(a["permis"]))
        d = trouver_tache(db, t)[1]
        non = sorted(interdits(db, d["id"]))
        if a.get("repetition") or en_repetition(db, d["id"]):
            copie = commencer_repetition(db, t)
            return t, f"Tâche {t} commencée, en répétition.\nTravaille SEULEMENT dans cette copie : {copie}\nPuis appelle verifier avec tache={t}. Les vrais fichiers ne changeront que si l'utilisateur accepte." + (
                f"\nIntouchable, même si on te le demande : {', '.join(non)}" if non else "")
        return t, f"Tâche {t} commencée. Fais le travail, puis appelle verifier avec tache={t} avant de répondre." + (
            f"\nIntouchable, même si on te le demande : {', '.join(non)}" if non else "")
    t, d = trouver_tache(db, a["tache"])
    if nom == "verifier":
        if a.get("permis"):
            if json.loads(t["permis"]):
                raise Erreur("Les permis de cette tâche sont déjà fixés. Une IA ne peut pas les élargir après coup.")
            lus = [lire_permis(Path(d["chemin"]), p) for p in a["permis"]]
            refuser_interdits(db, d, lus)
            db.execute("UPDATE taches SET permis=? WHERE id=?", (json.dumps(lus), t["id"]))
        rep = repetition_de(db, t["id"])
        if rep:
            avant = rep["statut"]
            ev = evaluer_repetition(db, rep)
            rep = repetition_de(db, t["id"])
            if rep["statut"] == "attente" and avant != "attente":
                prevenir(tr(f"Une IA attend ton accord dans {Path(d['chemin']).name}. Ouvre Rembobine pour voir ses changements."))
            return t["id"], rapport_repetition(db, rep, ev)
        return t["id"], rapport(evaluer(db, t["id"]), t["id"])
    rep = repetition_de(db, t["id"])
    if rep:
        ev, rates = corriger_repetition(db, rep, a.get("elements") or None)
        return t["id"], "\n".join(rates + [rapport_repetition(db, repetition_de(db, t["id"]), ev)])
    ev, rates = corriger(db, t["id"], a.get("elements") or None)
    return t["id"], "\n".join(rates + [rapport(ev, t["id"])])


def cmd_mcp(db, a):
    global dit
    dit = lambda *x: print(tr(" ".join(map(str, x))), file=sys.stderr, flush=True)     # stdout est réservé au protocole
    db.close()
    vivant = {"tache": None, "t": 0}
    ici = {"mod": sys.modules[__name__], "date": Path(__file__).stat().st_mtime_ns}

    def a_jour():
        """L'IA garde ce programme ouvert des jours : si le fichier a été mis à jour, on prend le nouveau sans la relancer."""
        try:
            t = Path(__file__).stat().st_mtime_ns
            if t != ici["date"]:
                spec = importlib.util.spec_from_file_location(f"rembobine_{t}", __file__)
                neuf = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(neuf)
                if neuf.VERSION >= ici["mod"].VERSION:
                    neuf.ouvrir().close()
                    neuf.dit, ici["mod"] = dit, neuf
                ici["date"] = t
        except Exception as e:                  # fichier en cours d'écriture : on reste sur l'ancien et on réessaie
            dit(f"Rembobine : {e}")
        try:
            b = ouvrir()                        # rouvert à chaque fois : gardé ouvert, il empêcherait Windows de le réparer
            try:
                ici["mod"].choisir_langue(b)
            finally:
                b.close()
        except (sqlite3.Error, Erreur, OSError) as e:
            dit(f"Rembobine : {e}")
        return ici["mod"]

    def battre():                               # garde la session ouverte tant que l'IA travaille
        while True:
            time.sleep(5)
            if not vivant["tache"] or time.time() - vivant["t"] >= 600:
                continue
            try:
                b = ouvrir()
            except (sqlite3.Error, Erreur, OSError):
                continue
            try:
                b.execute("UPDATE sessions SET vu=? WHERE fin IS NULL AND id=(SELECT session FROM taches WHERE id=?)",
                          (time.time(), vivant["tache"]))
            except sqlite3.Error:
                pass
            finally:
                b.close()
    threading.Thread(target=battre, daemon=True).start()

    def repondre(m):
        p = m.get("params") or {}
        meth, v = m.get("method"), (p.get("_meta") or {}).get("io.modelcontextprotocol/protocolVersion")
        base = {"resultType": "complete"} if v else {}
        if v and v not in VERSIONS:
            return {"error": {"code": -32022, "message": "Version non prise en charge",
                              "data": {"supported": VERSIONS, "requested": v}}}
        identite = {"name": "rembobine", "title": "Rembobine", "version": "1.0"}
        if meth == "initialize":                # clients d'avant juillet 2026
            v0 = p.get("protocolVersion")
            return {"result": {"protocolVersion": v0 if v0 in VERSIONS[1:] else VERSIONS[1], "capabilities": {"tools": {}},
                               "serverInfo": identite, "instructions": CONSIGNES}}
        if meth == "server/discover":
            return {"result": {"resultType": "complete", "supportedVersions": VERSIONS, "capabilities": {"tools": {}},
                               "instructions": CONSIGNES, "ttlMs": 3600000, "cacheScope": "public",
                               "_meta": {"io.modelcontextprotocol/serverInfo": identite}}}
        if meth == "ping":
            return {"result": {}}
        if meth == "tools/list":
            return {"result": {**base, "tools": a_jour().OUTILS, **({"ttlMs": 3600000, "cacheScope": "public"} if v else {})}}
        if meth == "tools/call":
            nom, mod = p.get("name"), a_jour()
            if nom not in {o["name"] for o in mod.OUTILS}:
                return {"error": {"code": -32602, "message": f"Outil inconnu : {nom}"}}
            try:
                vivant["tache"], txt = mod.outil(db, nom, p.get("arguments") or {})
                vivant["t"], faux = time.time(), False
            except (Erreur, mod.Erreur) as e:
                txt, faux = str(e), True
                if "n'est pas surveillé" in txt:
                    txt += " Demande à l'utilisateur de l'ajouter lui-même dans Rembobine."
            except (KeyError, TypeError, ValueError) as e:
                txt, faux = f"Argument manquant ou invalide : {e}", True
            return {"result": {**base, "content": [{"type": "text", "text": txt}], "isError": faux}}
        return {"error": {"code": -32601, "message": f"Méthode inconnue : {meth}"}}

    for ligne in sys.stdin.buffer:
        if not ligne.strip():
            continue
        try:
            m = json.loads(ligne)
            assert isinstance(m, dict)
        except (ValueError, AssertionError):
            r, mid = {"error": {"code": -32700, "message": "JSON illisible"}}, None
        else:
            if "id" not in m or "method" not in m:
                continue
            mid = m["id"]
            try:
                r = repondre(m)
            except Exception as e:
                r = {"error": {"code": -32603, "message": f"Problème interne : {e}"}}
        sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", "id": mid, **ici["mod"].tr_tout(r)}, ensure_ascii=False).encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()


def cmd_crochet(db, a):
    """Appelé par Claude Code. Note la vraie demande, puis refuse un « c'est fait » non vérifié."""
    global dit
    dit = lambda *x: None
    try:
        e = json.loads(sys.stdin.buffer.read())
        ici = Path(e["cwd"]).resolve()
        if e["hook_event_name"] == "PreToolUse":
            prot, sauf, modes, seuls = [], [], {}, set()
            for d in db.execute("SELECT * FROM dossiers").fetchall():
                racine = os.path.realpath(d["chemin"])
                reps = [os.path.realpath(x["copie"]) for x in db.execute("SELECT copie FROM repetitions WHERE dossier=? AND statut IN ('encours','attente') ORDER BY id", (d["id"],))]
                for l in interdits(db, d["id"]):
                    prot += [os.path.realpath(x if l == "." else os.path.join(x, l)) for x in (racine, *reps)]
                if en_repetition(db, d["id"]):
                    modes[racine] = reps[-1] if reps else ""
                sauf += reps
                if db.execute("SELECT 1 FROM sans_copie WHERE dossier=?", (d["id"],)).fetchone() and Path(d["chemin"]).is_dir():
                    examiner(db, d)         # la place est peut-être revenue
                    seuls |= {os.path.realpath(os.path.join(racine, l[0])) for l in db.execute("SELECT chemin FROM sans_copie WHERE dossier=?", (d["id"],))}
            q = outil_touche(e, prot + [m for m in (*modes, *seuls) if m not in prot], sauf) if prot or modes or seuls else None
            if q:
                if q in seuls and q not in prot and q not in modes:
                    m = (f"« {os.path.basename(q)} » n'a pas de copie à jour, parce que le disque est presque plein. Si tu le changes, son contenu actuel sera perdu. "
                         "Ne le change pas, et dis à l'utilisateur de libérer de la place.")
                elif q in modes and q not in prot:
                    m = (f"« {os.path.basename(q)} » est en répétition : ne change pas les vrais fichiers. Travaille seulement dans la copie : {modes[q]}" if modes[q] else
                         f"« {os.path.basename(q)} » est en répétition : ne change pas les vrais fichiers. Appelle d'abord commencer (outil Rembobine), puis travaille dans la copie qu'il te donne.")
                else:
                    m = f"« {os.path.basename(q)} » est intouchable : l'utilisateur interdit aux IA de le changer. N'essaie pas autrement, dis-le-lui."
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": tr(m)}}, ensure_ascii=True))
            return 0
        for d in db.execute("SELECT * FROM dossiers WHERE id NOT IN (SELECT dossier FROM pauses)").fetchall():
            p = Path(d["chemin"])
            if not (p == ici or p in ici.parents or ici in p.parents) or not p.is_dir():
                continue
            examiner(db, d)
            if e["hook_event_name"] == "UserPromptSubmit":
                db.execute("INSERT INTO demandes(dossier,client,texte,depart,quand) VALUES(?,?,?,?,?)",
                           (d["id"], e.get("session_id"), str(e.get("prompt", ""))[:4000], dernier_id(db, d["id"]), time.time()))
                continue
            q = db.execute("SELECT * FROM demandes WHERE dossier=? AND client=? ORDER BY id DESC",
                           (d["id"], e.get("session_id"))).fetchone()
            if not q or e.get("stop_hook_active"):
                continue
            rep = db.execute("SELECT * FROM repetitions WHERE dossier=? AND debut>=? AND statut='encours' ORDER BY id DESC", (d["id"], q["quand"])).fetchone()
            if rep and changes_copie(rep)[0]:
                print(json.dumps({"decision": "block", "reason": tr(f"Ta copie de travail a changé sans vérification. Appelle verifier avec tache={rep['tache']} (outil Rembobine) avant de répondre.")}, ensure_ascii=True))
                return 0
            fin = dernier_id(db, d["id"])
            chg = db.execute("SELECT DISTINCT chemin FROM changements WHERE dossier=? AND id>? AND avant IS NOT apres",
                             (d["id"], q["depart"])).fetchall()
            t = db.execute("SELECT * FROM taches WHERE dossier=? AND debut>=? ORDER BY id DESC", (d["id"], q["quand"])).fetchone()
            if not chg or (t and t["statut"] == "verifie" and t["jusqua"] >= fin):
                continue
            if t:
                quoi = f"Appelle verifier avec tache={t['id']} (outil Rembobine) avant de répondre."
            else:
                sid = nouvelle_session(db, d, "ia", q["texte"][:80])
                tid = db.execute("INSERT INTO taches(dossier,session,demande,vraie,permis,depart,debut,statut) "
                                 "VALUES(?,?,?,?,'[]',?,?,'ouvert')",
                                 (d["id"], sid, q["texte"], q["texte"], q["depart"], time.time())).lastrowid
                quoi = (f"Appelle verifier (outil Rembobine) avec tache={tid} et permis= seulement ce que la demande "
                        "autorisait, puis corrige ce qui dépasse.")
            noms = ", ".join(c["chemin"] for c in chg[:5])
            print(json.dumps({"decision": "block", "reason": tr(f"Des fichiers ont changé dans {p.name} ({noms}) sans vérification. {quoi}")},
                             ensure_ascii=True))
            return 0
    except Exception as x:                      # un contrôle en panne ne doit jamais bloquer le travail
        if est_abime(x):
            rouvrir(db).close()
        print(f"Rembobine : {x}", file=sys.stderr)
    return 0


IAS = {"claude-code": "Claude Code", "claude": "Claude (application)", "codex": "Codex", "cursor": "Cursor"}


def conf_ia(ia):
    """Le fichier de réglages où cette IA cherche ses outils."""
    m = Path.home()
    if ia == "claude-code":
        return m / ".claude/settings.json"
    if ia == "cursor":
        return m / ".cursor/mcp.json"
    if ia == "codex":
        return Path(os.environ.get("CODEX_HOME") or m / ".codex") / "config.toml"
    if sys.platform == "darwin":
        return m / "Library/Application Support/Claude/claude_desktop_config.json"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", m)) / "Claude/claude_desktop_config.json"
    return m / ".config/Claude/claude_desktop_config.json"


def trouver_claude():
    """Une application ouverte depuis le Dock n'a pas le PATH du Terminal : on regarde aussi aux endroits habituels."""
    exe = shutil.which("claude")
    if exe:
        return exe
    m = Path.home()
    lieux = [m / ".local/bin/claude", m / ".claude/local/claude", Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude"),
             m / ".npm-global/bin/claude", *sorted(m.glob(".nvm/versions/node/*/bin/claude"), reverse=True)]
    return next((str(x) for x in lieux if x.is_file() and os.access(x, os.X_OK)), None)


def lire_conf(f):
    try:
        conf = json.loads(f.read_text(encoding="utf-8") or "{}") if f.exists() else {}
        if isinstance(conf, dict):
            return conf
    except (ValueError, OSError):
        pass
    raise Erreur(f"{f} est illisible. Je n'y ai pas touché.")


def ecrire_conf(f, conf):
    """conf : un dictionnaire (JSON) ou un texte déjà prêt (TOML)."""
    f = f.resolve()
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists():
        shutil.copy2(f, f.with_name(f.name + ".avant-rembobine"))
    tmp = f.with_name(f.name + ".rembobine-tmp")
    tmp.write_text(conf if isinstance(conf, str) else json.dumps(conf, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if f.exists():
        shutil.copymode(f, tmp)
    os.replace(tmp, f)


def entree_mcp(script=None):
    return {"command": sys.executable, "args": [str(script or DEPOT / "rembobine.py"), "mcp"], "env": {"REMBOBINE_DEPOT": str(DEPOT)}}


SECTION = re.compile(r"(?ms)^[ \t]*\[mcp_servers\.(?:rembobine|\"rembobine\")(?:\.[^\]\n]*)?\][^\n]*\n.*?(?=^[ \t]*\[|\Z)")


def crochets(conf, script, retirer):
    """Ajoute ou enlève nos déclencheurs dans la configuration de Claude Code ou de Codex, sans toucher aux autres."""
    ligne = [sys.executable, str(script), "crochet"]
    ligne = subprocess.list2cmdline(ligne) if os.name == "nt" else shlex.join(ligne)
    if DEPOT != (Path.home() / ".rembobine").resolve() and os.name != "nt":
        ligne = f"REMBOBINE_DEPOT={shlex.quote(str(DEPOT))} {ligne}"
    c = conf.setdefault("hooks", {})
    for ev in ("UserPromptSubmit", "PreToolUse", "Stop"):
        garde = [g for g in c.get(ev, []) if not any("rembobine.py" in str(h.get("command", "")) for h in g.get("hooks", []))]
        c[ev] = garde + ([] if retirer else [{"hooks": [{"type": "command", "command": ligne, "timeout": 60}]}])
        if not c[ev]:
            del c[ev]
    if not c:
        del conf["hooks"]
    return conf


def brancher_codex(retirer):
    f, script = conf_ia("codex"), DEPOT / "rembobine.py"
    try:
        t = f.read_text(encoding="utf-8") if f.exists() else ""
    except (OSError, UnicodeDecodeError):
        raise Erreur(f"{f} est illisible. Je n'y ai pas touché.")
    if re.search(r"(?m)^\s*(?:mcp_servers\s*=|mcp_servers\.rembobine\b|\[mcp_servers\]\s*$)", t):
        raise Erreur(f"{f} est écrit d'une façon que je ne sais pas modifier. Utilise « Copier le réglage ».")
    h = lire_conf(f.with_name("hooks.json"))
    neuf = SECTION.sub("", t)
    if not retirer:
        installer_programme()
        q, x = lambda v: json.dumps(v, ensure_ascii=False), entree_mcp(script)
        neuf = neuf.rstrip("\n") + ("\n\n" if neuf.strip() else "") + "[mcp_servers.rembobine]\n" \
            f"command = {q(x['command'])}\nargs = {q(x['args'])}\n\n[mcp_servers.rembobine.env]\n" + "".join(f"{k} = {q(v)}\n" for k, v in x["env"].items())
    if neuf != t:
        ecrire_conf(f, neuf)
    h = crochets(h, script, retirer)
    g = f.with_name("hooks.json")
    if h or g.exists():
        ecrire_conf(g, h)
    if retirer:
        return "Codex est débranché. Quitte-le complètement, puis rouvre-le."
    return "Codex est branché. Rouvre-le, tape /hooks et accepte les déclencheurs de Rembobine : sans ça, il ne peut pas être arrêté."


def etat_ias():
    """Les IA présentes sur cet ordinateur, branchées ou non."""
    out = []
    for ia, nom in IAS.items():
        f, vieux = conf_ia(ia), False
        try:
            if ia == "codex":
                b = bool(SECTION.search(f.read_text(encoding="utf-8") if f.exists() else ""))
            else:
                c = lire_conf(f)
                b = "rembobine.py" in json.dumps(c.get("hooks", {})) if ia == "claude-code" else "rembobine" in (c.get("mcpServers") or {})
                # branché avant la v16 : il manque le déclencheur qui arrête l'IA
                vieux = b and ia == "claude-code" and "rembobine.py" not in json.dumps(c["hooks"].get("PreToolUse", []))
        except (Erreur, OSError, UnicodeDecodeError):
            b = False
        if b or (trouver_claude() if ia == "claude-code" else f.parent.is_dir()):
            out.append({"id": ia, "nom": tr(nom), "branche": b, "vieux": vieux, "fichier": str(f)})
    return out


def brancher(ia, retirer=False):
    if ia == "codex":
        return brancher_codex(retirer)
    f, nom = conf_ia(ia), IAS[ia]
    exe = trouver_claude() if ia == "claude-code" else None
    if ia == "claude-code" and not exe and not retirer:
        raise Erreur("Claude Code n'est pas installé, ou introuvable sur cet ordinateur.")
    conf = lire_conf(f)                     # avant de toucher à quoi que ce soit
    script = DEPOT / "rembobine.py" if retirer else installer_programme()
    if ia != "claude-code":
        srv = conf.get("mcpServers")
        srv = conf["mcpServers"] = srv if isinstance(srv, dict) else {}
        srv.pop("rembobine", None)
        if not retirer:
            srv["rembobine"] = entree_mcp(script)
        ecrire_conf(f, conf)
    else:
        env = {**os.environ, "PATH": os.pathsep.join([str(Path(exe).parent), os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"])} if exe else None
        cmd = [sys.executable, str(script), "mcp"]
        if exe:
            subprocess.run([exe, "mcp", "remove", "--scope", "user", "rembobine"], capture_output=True, env=env, timeout=60)
        if not retirer:
            x = subprocess.run([exe, "mcp", "add", "--scope", "user", "rembobine", "-e", f"REMBOBINE_DEPOT={DEPOT}", "--", *cmd],
                               capture_output=True, text=True, env=env, timeout=60)
            if x.returncode:
                raise Erreur(f"Claude Code a refusé : {(x.stderr or x.stdout).strip()}")
            conf = lire_conf(f)
        crochets(conf, script, retirer)
        ecrire_conf(f, conf)
    if retirer:
        return f"{nom} est débranché. Quitte-le complètement, puis rouvre-le."
    return f"{nom} est branché. Quitte-le complètement, puis rouvre-le."


def cmd_brancher(db, a):
    if a.ia == "autre":
        dit("À coller dans la configuration MCP de ton IA :\n")
        dit(json.dumps({"mcpServers": {"rembobine": entree_mcp(installer_programme())}}, indent=2, ensure_ascii=False))
        dit("\nPlus simple : brancher claude-code, brancher claude ou brancher cursor, brancher codex")
        return 0
    if not a.oui:
        dit(f"{'Retirer' if a.retirer else 'Ajouter'} l'outil Rembobine dans {conf_ia(a.ia)}" + (
            ", avec trois déclencheurs :\n  - ta demande est notée, sur cet ordinateur seulement, dans un dossier surveillé ;\n"
            "  - l'IA est arrêtée si elle vise un dossier intouchable ;\n  - elle doit faire vérifier ses changements avant de terminer." if a.ia in ("claude-code", "codex") and not a.retirer else "."))
        try:
            if not oui("Continuer ? (o/n) "):
                return 1
        except EOFError:
            return 1
    dit(brancher(a.ia, a.retirer))


def api_brancher(db, q):
    if q.get("ia") == "autre":
        installer_programme()
        return {"messages": ["Copié. Colle-le dans les réglages MCP de ton IA."]}
    if q.get("ia") not in IAS:
        raise Erreur("IA inconnue.")
    return {"messages": [brancher(q["ia"], bool(q.get("retirer")))]}


def cmd_controles(db, a):
    for t in db.execute("SELECT * FROM taches ORDER BY id DESC LIMIT 20").fetchall():
        dit(f"  {t['id']:>4}  {heure(t['debut'])}  {tr(STATUTS[t['statut']]):14} {t['demande'][:70]}")
    if a.tache:
        dit(rapport(evaluer(db, a.tache), a.tache))


STATUTS = {"ouvert": "non vérifié", "verifie": "vérifié", "depassement": "dépassement", "rien": "rien changé",
           "illisible": "incomplet", "attente": "à accepter", "accepte": "accepté", "refuse": "refusé"}


def api_corriger(db, q):
    ev, rates = corriger(db, int(q["tache"]), q.get("elements") or None)
    return {"messages": rates or ["C'est remis. Les changements permis sont restés."], "attention": bool(rates)}


