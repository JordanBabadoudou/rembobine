# ---------------------------------------------------------------- actions de la page

MOMENT = 600                    # ce qui arrive aux mêmes fichiers en moins de 10 min forme une seule histoire
BREFS = {}                      # (type, avant, après, langue) -> ce qui a changé, en bref


def bref(nom, a, b, budget):
    """Le changement en deux mots, pour l'historique. Calculé peu à peu pour ne pas ralentir la page."""
    cle = (nom.lower().rsplit(".", 1)[-1], a, b, LANGUE)
    if cle in BREFS or time.time() > budget[0]:
        return BREFS.get(cle)
    out = []
    try:
        if max(objet(a).stat().st_size, objet(b).stat().st_size) < 8_000_000 and cle[0] not in IMAGES:
            v = comparer(nom, a, b)
            for x in v["phrases"][:3] if v["genre"] != "autre" else []:
                m = re.fullmatch(r"(?:« (.+?) » passe de (.+) à (.+)\.|« (.+?) » devient « (.+?) »\.)", x)
                out.append([m[1] or "", m[2] or m[4], m[3] or m[5]] if m else [tr(x)])
            if len(v["phrases"]) > 3:
                out.append(len(v["phrases"]) - 3)
    except OSError:
        pass
    if len(BREFS) > 4000:
        BREFS.clear()
    BREFS[cle] = out
    return out


def raconter(s, a, b, deplace):
    """Ce que cette étape a fait, en un mot : (mot, heure)."""
    if deplace:
        return "remis" if s["genre"] == "retour" else "déplacé", None
    if s["genre"] != "retour":
        return verbe(a, b), None
    if b is None:
        return "enlevé", None
    m = re.match(r"version de (\d\d:\d\d)", s["nom"])
    if m:
        return "remis comme à", m[1]
    return ("récupéré" if s["nom"].startswith("récupération") or a is None else "corrigé" if s["nom"].startswith(("correction", "un seul")) else "remis"), None


def histoires(db, d, sessions, budget):
    """L'historique raconté : une histoire par groupe de fichiers, au lieu d'une ligne par session."""
    actuel, qui, derniere, out = etat_actuel(db, d), {}, {}, []
    for s in reversed(sessions):
        if s["genre"] == "depart":
            continue
        res = resume_session(db, s["id"])
        dep = deplaces(db, s["id"], res)
        net = {x: v for x, v in res.items() if v[0] != v[1]}
        active = s["genre"] == "ia" and s["fin"] is None and s["vu"] > time.time() - SESSION_VIVANTE
        if not net and not active:
            continue
        for x, y in dep.items():                # un fichier déplacé reste le même fichier
            qui[y] = qui.setdefault(x, (x, s["id"]))
        objets = {qui.setdefault(x, (x, s["id"])): x for x in net if x not in dep}
        cs = [derniere.get(o) for o in objets]
        g = cs[0] if cs and cs[0] is not None and all(c is cs[0] for c in cs) else None
        if not (g and set(g["objets"]) == set(objets) and s["debut"] - g["vu"] <= MOMENT and s["genre"] != "ia"
                and (g["ia"] is None or s["genre"] == "retour")):
            g = {"etapes": [], "objets": {}, "chemins": {}, "ia": s["nom"] if s["genre"] == "ia" else None, "alerte": False}
            out.append(g)
        mots_ = {raconter(s, *net[x][:2], x in dep.values()) for x in objets.values()}
        mot, h = mots_.pop() if len(mots_) == 1 else (None, None)
        n = compter(db, s["id"])
        g["etapes"].append({"id": s["id"], "debut": s["debut"], "quoi": mot, "heure": h, "n": n})
        g["vu"], g["active"], g["debut"] = max(s["vu"], s["debut"]), active, s["debut"]
        g["alerte"] = g["alerte"] or (s["genre"] != "retour" and n["supprimé"] >= ALERTE)
        for o, x in objets.items():
            g["objets"][o] = x
            derniere[o] = g
        for x, (a, b, _) in net.items():
            g["chemins"].setdefault(x, [a, b])[1] = b
    res, non = [], interdits(db, d["id"])
    for g in sorted(out, key=lambda g: g["etapes"][-1]["id"], reverse=True):     # la plus récente en premier
        ch, noms = g["chemins"], sorted(g["objets"].values())
        change = {x: v for x, v in ch.items() if v[0] != v[1]}
        vrai = {x: v for x, v in change.items() if x in g["objets"].values()}
        un = noms[0] if len(noms) == 1 else None
        dossiers = {x.rpartition("/")[0] for x in noms}
        h = {"cle": ",".join(str(e["id"]) for e in g["etapes"]), "debut": g["debut"], "ia": g["ia"], "active": g["active"], "alerte": g["alerte"], "interdit": g["ia"] is not None and any(sous(x, non) for x in ch),
             "etapes": g["etapes"], "total": len(noms), "noms": noms[:3], "dans": dossiers.pop() if len(dossiers) == 1 else "",
             "rien": bool(ch) and not change and all(v[1] is None for v in ch.values()),
             "pareil": bool(ch) and not change and any(v[1] for v in ch.values()),
             "revenu": bool(change) and all(actuel.get(x) == v[0] for x, v in change.items()),
             "annulable": any(actuel.get(x) == v[1] for x, v in change.items()),
             "parti": bool(change) and all(v[1] is None for v in change.values()),
             "vue": bool(un and un in vrai and all(vrai[un])), "bref": []}
        if h["vue"]:
            h["bref"] = bref(un, *vrai[un], budget)
        if h["rien"]:
            h["recup"] = [x for x in noms if x not in actuel]
        res.append(h)
    return res


def direct(db, d, depuis=None, budget=None):
    """Les derniers changements, un par un ou par paquet, du plus ancien au plus récent."""
    if depuis is None:
        cs = db.execute("SELECT * FROM (SELECT c.*,s.genre,s.nom FROM changements c JOIN sessions s ON s.id=c.session WHERE c.dossier=? "
                        "AND s.genre<>'depart' ORDER BY c.id DESC LIMIT 40) ORDER BY id", (d["id"],)).fetchall()
    else:
        cs = db.execute("SELECT c.*,s.genre,s.nom FROM changements c JOIN sessions s ON s.id=c.session WHERE c.dossier=? AND c.id>? "
                        "AND s.genre<>'depart' ORDER BY c.id LIMIT 20000", (d["id"], depuis)).fetchall()
    arrives, out = {c["deplace"] for c in cs if c["deplace"]}, []
    non = interdits(db, d["id"])
    for c in cs:
        if c["avant"] == c["apres"] or (c["avant"] is None and c["chemin"] in arrives):
            continue
        v = "déplacé" if c["deplace"] else verbe(c["avant"], c["apres"])
        x = {"id": c["id"], "quand": c["quand"], "chemin": c["deplace"] or c["chemin"], "quoi": v, "n": 1, "qui": c["genre"], "nom": c["nom"] if c["genre"] == "ia" else "",
             "interdit": c["genre"] == "ia" and sous(c["chemin"], non), "bref": bref(c["chemin"], c["avant"], c["apres"], budget or [time.time() + .3]) if c["avant"] and c["apres"] else []}
        u = out[-1] if out else None
        if u and u["quoi"] == v and u["qui"] == x["qui"] and x["quand"] - u["quand"] < 1.5 and v != "modifié":
            u["n"], u["id"], u["interdit"] = u["n"] + 1, x["id"], u["interdit"] or x["interdit"]
        else:
            out.append(x)
    return {"lignes": out[-60:], "dernier": cs[-1]["id"] if cs else depuis or dernier_id(db, d["id"])}


def api_direct(db, q):
    return direct(db, dossier_no(db, q), int(q["depuis"]) if q.get("depuis") else None)


def cmd_direct(db, a):
    """La même chose dans un terminal, pour un serveur."""
    ds = [trouver_dossier(db, a.dossier)] if a.dossier else db.execute("SELECT * FROM dossiers").fetchall()
    if not ds:
        raise Erreur("Aucun dossier surveillé pour l'instant.")
    teinte = {"créé": 32, "supprimé": 31, "modifié": 36, "déplacé": 35} if sys.stdout.isatty() else {}
    pos = {}
    while True:
        for d in ds:
            r = direct(db, d, pos.get(d["id"]), [time.time() + 5])
            pos[d["id"]] = r["dernier"]
            for x in r["lignes"]:
                c = f"\033[{teinte[x['quoi']]}m" if teinte else ""
                b = "  ".join(f"{y[0]} {y[1]} → {y[2]}".strip() if isinstance(y, list) and len(y) == 3 else y[0] if isinstance(y, list) else f"+{y}" for y in x["bref"] or [])
                print(f"{heure(x['quand'], '%H:%M:%S')}  {tr('IA') if x['qui'] == 'ia' else '  '}  {c}{tr(x['quoi']):9}{chr(27) + '[0m' if c else ''} "
                      f"{Path(d['chemin']).name}/{x['chemin']}" + (f" (+{x['n'] - 1})" if x["n"] > 1 else "") + (f"  {b}" if b else "")
                      + (f"  ⚠ {tr('INTOUCHABLE')}" if x["interdit"] else ""), flush=True)
        if a.fini:
            return 0
        time.sleep(1)


def api_interdit(db, q):
    """Ajoute ou lève une interdiction. Seul l'utilisateur le fait, depuis la page ou le terminal."""
    if q.get("dossier"):
        d, r = dossier_no(db, q), str(q["chemin"])
    else:
        c = Path(str(q["chemin"])).expanduser().resolve()
        l = [x for x in db.execute("SELECT * FROM dossiers").fetchall() if c == Path(x["chemin"]).resolve() or Path(x["chemin"]).resolve() in c.parents]
        if not l:
            raise Erreur("Cet endroit n'est pas dans un dossier surveillé. Fais-le surveiller d'abord.")
        d = l[0]
        r = c.relative_to(Path(d["chemin"]).resolve()).as_posix()
    if q.get("retirer"):
        db.execute("DELETE FROM interdits WHERE dossier=? AND chemin=?", (d["id"], r))
        return {"messages": [f"Les IA peuvent de nouveau changer « {Path(d['chemin']).name if r == '.' else r} »."]}
    db.execute("INSERT OR IGNORE INTO interdits VALUES(?,?)", (d["id"], r))
    return {"messages": [f"Aucune IA n'a plus le droit de changer « {Path(d['chemin']).name if r == '.' else r} »."]}


def cmd_intouchable(db, a):
    if a.chemin:
        dit(api_interdit(db, {"chemin": a.chemin, "retirer": a.retirer})["messages"][0])
    for l in db.execute("SELECT d.chemin d, i.chemin c FROM interdits i JOIN dossiers d ON d.id=i.dossier ORDER BY 1,2").fetchall():
        dit("  " + str(Path(l["d"]) / l["c"]))


def api_annuler_histoire(db, q):
    """Annule toute une histoire d'un coup : chaque fichier revient à ce qu'il était avant la première étape."""
    ids = sorted({int(x) for x in str(q["cle"]).split(",")})
    ss = [trouver_session(db, i) for i in ids]
    d = ss[0][1]
    if any(x["id"] != d["id"] or s["genre"] == "depart" for s, x in ss):
        raise Erreur("Cette session vient d'un autre dossier.")
    if len(ids) == 1:
        return commande(cmd_annuler, db, session=ids[0], fichier=None, forcer=False)
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    etat, ch = etat_actuel(db, d), {}
    for i in ids:
        for x, (a, b, mode) in resume_session(db, i).items():
            ch.setdefault(x, [a, b, mode])[1] = b
    plan = {x: (a, mode) for x, (a, b, mode) in ch.items() if a != b and etat.get(x) == b and etat.get(x) != a
            and not est_rembobine(Path(d["chemin"]) / x)}
    if not plan:
        return {"messages": ["Rien à annuler."], "attention": True}
    return commande(lambda db, _: restaurer(db, d, plan, f"annulation de la session {ids[0]}", ill), db)


def nombre_de_cote(db):
    if not db.execute("SELECT 1 FROM de_cote LIMIT 1").fetchone():
        return 0                                # presque toujours
    utiles = hashs_utiles(db)
    return sum(1 for l in db.execute("SELECT hash FROM de_cote WHERE jusqua>=?", (time.time(),)) if l[0] not in utiles and objet(l[0]).is_file())


def api_etat(db, q):
    pauses, res, budget = en_pause(db), [], [time.time() + .5]
    for d in db.execute("SELECT * FROM dossiers ORDER BY chemin").fetchall():
        sessions = []
        for s in db.execute("SELECT * FROM sessions WHERE dossier=? ORDER BY id DESC LIMIT 60", (d["id"],)).fetchall():
            n, tout = compter(db, s["id"]), resume_session(db, s["id"])
            cibles = set(deplaces(db, s["id"], tout).values())
            noms = [r.rsplit("/", 1)[-1] for r, x in tout.items() if x[0] != x[1] and r not in cibles]
            sessions.append({"id": s["id"], "genre": s["genre"], "nom": s["nom"] if s["genre"] == "ia" else tr(s["nom"]), "debut": s["debut"],
                             "active": s["genre"] == "ia" and s["fin"] is None
                             and s["vu"] > time.time() - SESSION_VIVANTE,
                             "n": n, "noms": noms[:3], "total": len(noms), "alerte": s["genre"] != "retour" and n["supprimé"] >= ALERTE})
        taches = []
        for t in db.execute("SELECT * FROM taches WHERE dossier=? ORDER BY id DESC LIMIT 30", (d["id"],)).fetchall():
            r = json.loads(t["rapport"] or "{}")
            taches.append({"id": t["id"], "demande": t["demande"], "vraie": t["vraie"], "statut": t["statut"], "debut": t["debut"],
                           "verifie": t["verifie"], "permis": [p["brut"] for p in json.loads(t["permis"])],
                           "nb": r.get("nb", [0, 0]), "bons": r.get("bons", [])[:30], "mauvais": r.get("mauvais", [])[:60]})
        res.append({"repetition": en_repetition(db, d["id"]), "a_accepter": [voir_repetition(db, x) for x in db.execute(
            "SELECT * FROM repetitions WHERE dossier=? AND statut='attente' ORDER BY id DESC LIMIT 5", (d["id"],)).fetchall()], "histoires": histoires(db, d, db.execute("SELECT * FROM sessions WHERE dossier=? ORDER BY id DESC LIMIT 60", (d["id"],)).fetchall(), budget),
                    "taches": taches, "id": d["id"], "chemin": d["chemin"], "pause": d["id"] in pauses,
                    "statut": STATUT.get(d["id"], ""), "sessions": sessions})
    ok = float(reglage(db, "double_ok", "0"))
    py = "python" if os.name == "nt" else "python3"
    return {"commande": f"{py} {shlex.quote(str(Path(__file__).resolve()))}", "mac": sys.platform == "darwin", "appli": appli_mac().exists(), "par": ETAT_FENETRE.get("par", "terminal"),
            "theme": theme_choisi(db), "de_cote": nombre_de_cote(db), "disparus": alerte_en_cours(db), "version": VERSION, "public": bool(DEPOT_PUBLIC), "bilan": STATUT.get("bilan"), "soir": reglage(db, "soir") == "1", "appli_vieille": version_appli() < APPLI, "interdits": [{"dossier": l["d"], "chemin": l["c"], "dans": l["n"]} for l in db.execute("SELECT i.dossier d, i.chemin c, d.chemin n FROM interdits i JOIN dossiers d ON d.id=i.dossier ORDER BY 3,2")], "langue": reglage(db, "langue", "auto"), "ias": etat_ias(), "conf": json.dumps({"mcpServers": {"rembobine": entree_mcp()}}, indent=2, ensure_ascii=False), "dossiers": res, "espace": espace(), "jours": int(reglage(db, "jours", str(JOURS))),
            "demarrage": fichier_demarrage().exists(),
            "double": {"chemin": reglage(db, "double"), "ok": ok // 60 * 60, "statut": STATUT.get("double", "")}}


def api_voir(db, q):
    s, d = trouver_session(db, int(q["session"]))
    etat, res, tout = etat_actuel(db, d), [], resume_session(db, s["id"])
    dep = deplaces(db, s["id"], tout)
    for r, (a, b, _) in sorted(tout.items()):
        if r in dep.values():
            continue
        if a == b:
            res.append({"chemin": r, "verbe": "créé puis supprimé" if a is None else "remis pareil",
                        "phrases": [], "etat": "deja"})
            continue
        maintenant = etat.get(r)
        res.append({"chemin": r, "verbe": f"déplacé vers {dep[r]}" if r in dep else verbe(a, b),
                    "phrases": comparer(r, a, b)["phrases"][:4] if a and b and len(res) < 100 else [], "compare": bool(a and b),
                    "etat": "deja" if maintenant == a else "ok" if maintenant == b else "conflit"})
    for x in res:
        x["verbe_dit"] = x["verbe"]
    return {"fichiers": res}


def api_explorer(db, q):
    p = Path(q.get("chemin") or Path.home()).expanduser().resolve()
    if not p.is_dir():
        raise Erreur(f"Dossier introuvable : {p}")
    try:
        sous = sorted((x.name for x in p.iterdir() if x.is_dir() and not x.name.startswith(".")), key=str.lower)
    except OSError:
        raise Erreur("Ce dossier ne peut pas être ouvert.")
    disques = [str(x) for b in ("/Volumes", "/media/" + Path.home().name, "/mnt") if Path(b).is_dir()
               for x in sorted(Path(b).iterdir()) if x.is_dir()]
    if os.name == "nt":
        disques = [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
    return {"disques": [{"nom": Path(x).name or x, "chemin": x} for x in disques], "chemin": str(p), "parent": str(p.parent) if p.parent != p else None,
            "sous": [{"nom": n, "chemin": str(p / n)} for n in sous[:500]]}


def api_ajouter(db, q):
    d = trouver_dossier(db, q["chemin"], creer=True)
    db.execute("DELETE FROM pauses WHERE dossier=?", (d["id"],))
    STATUT[d["id"]] = "Copie de départ en cours..."
    return {"messages": [f"{d['chemin']} est maintenant surveillé."]}


def api_pause(db, q):
    db.execute("INSERT OR IGNORE INTO pauses VALUES(?)", (int(q["dossier"]),))
    return {"messages": ["Surveillance arrêtée pour ce dossier. L'historique est gardé."]}


def api_double(db, q):
    if not q.get("chemin"):
        regler(db, "double", "")
        return {"messages": ["Double arrêté. Les fichiers déjà copiés restent sur l'autre disque."]}
    meme = choisir_double(db, q["chemin"])
    STATUT["double"] = ""
    return {"messages": ["Double activé. La première copie se fait dans les 30 prochaines secondes."] +
            (["⚠ C'est le même disque que tes fichiers : si ce disque meurt, tout est perdu."] if meme else [])}


def api_demarrage(db, q):
    demarrage(bool(q["actif"]))
    return {"messages": ["Rembobine surveillera dès l'ouverture de ta session." if q["actif"]
                         else "Démarrage automatique désactivé."]}


def api_jours(db, q):
    j = int(q["jours"])
    if j not in (0, 7, 30, 90, 365):
        raise Erreur("Durée inconnue.")
    regler(db, "jours", j)
    regler(db, "entretien", 0)
    return {"messages": ["L'historique sera gardé pour toujours." if not j else f"L'historique sera gardé {j} jours."]}


def api_application(db, q):
    app = fabriquer_appli()
    return {"messages": [f"Rembobine est dans {app.parent}. Ferme le Terminal, puis ouvre l'application."]}


THEMES = ("auto", "lagon", "grenade", "fougere", "large", "figue", "brume", "contraste")


def theme_choisi(db):
    t = reglage(db, "theme", "auto")
    return t if t in THEMES else "auto"      # les anciens thèmes (studio, nuit...) n'existent plus


def api_langue(db, q):
    if q.get("nom") not in LANGUES:
        raise Erreur("Langue inconnue.")
    regler(db, "langue", q["nom"])
    choisir_langue(db)
    return {"messages": []}


def cmd_langue(db, a):
    if a.choix:
        api_langue(db, {"nom": a.choix})
    dit(f"Langue : {reglage(db, 'langue')}")


def api_theme(db, q):
    if q.get("nom") not in THEMES:
        raise Erreur("Apparence inconnue.")
    regler(db, "theme", q["nom"])
    return {"messages": []}


def commande(fonction, db, **options):
    """Exécute une commande de rembobine.py et ramasse ce qu'elle aurait affiché."""
    global dit
    messages, vrai = [], dit
    dit = lambda *a: messages.append(" ".join(map(str, a)).strip())
    try:
        code = fonction(db, argparse.Namespace(oui=True, **options)) or 0
    finally:
        dit = vrai
    garde = [m for m in messages if not m.startswith(("enlever ", "remettre ", "rétablir ", "... et"))]
    garde = [m.replace(" (--forcer pour l'écraser)", ". Ouvre Détails pour choisir") for m in garde]
    return {"messages": garde, "attention": bool(code)}


def api_annuler(db, q):
    return commande(cmd_annuler, db, session=int(q["session"]), fichier=q.get("fichier"),
                    forcer=bool(q.get("forcer")))


def api_avant(db, q):
    d = db.execute("SELECT * FROM dossiers WHERE id=?", (int(q["dossier"]),)).fetchone()
    if not d:
        raise Erreur("Dossier inconnu.")
    if q.get("session"):                    # juste avant une étape de la bande
        s, _ = trouver_session(db, int(q["session"]))
        if s["dossier"] != d["id"]:
            raise Erreur("Cette session vient d'un autre dossier.")
        return commande(cmd_avant, db, dossier=d["chemin"], moment=[], instant=s["debut"], seulement=q.get("seulement"))
    return commande(cmd_avant, db, dossier=d["chemin"], moment=[str(q["moment"]).replace("T", " ")],
                    seulement=q.get("seulement"))


def dossier_no(db, q):
    d = db.execute("SELECT * FROM dossiers WHERE id=?", (int(q["dossier"]),)).fetchone()
    if not d:
        raise Erreur("Dossier inconnu.")
    return d


def api_apercu(db, q):
    d = dossier_no(db, q)
    t = trouver_session(db, int(q["session"]))[0]["debut"] if q.get("session") else \
        datetime.fromisoformat(str(q["moment"])).timestamp()
    with VERROU:
        plan, etat, _ = plan_avant(db, d, t)
    return {"fichiers": [{"chemin": r, "action": "enlever" if h is None else "ramener" if r not in etat else "rétablir"}
                         for r, (h, _) in sorted(plan.items())]}


def api_fichiers(db, q):
    d, mot = dossier_no(db, q), str(q.get("mot", "")).lower()
    l = [{"chemin": c[0], "n": c[1], "quand": c[2]} for c in db.execute(
        "SELECT chemin,count(DISTINCT apres),max(quand) FROM changements WHERE dossier=? GROUP BY chemin "
        "HAVING sum(avant IS NOT NULL)>0 ORDER BY 3 DESC", (d["id"],)) if mot in c[0].lower()]
    return {"fichiers": l[:200], "total": len(l)}


def api_versions(db, q):
    d = dossier_no(db, q)
    l, e = versions(db, d, q["chemin"]), etat_actuel(db, d).get(q["chemin"])
    for v in l[:40]:
        v["actuelle"] = v["hash"] == e
        v["ecarts"] = comparer(q["chemin"], e, v["hash"])["phrases"][:4] if e and not v["actuelle"] and l.index(v) < 15 else []
    return {"versions": l[:40], "existe": e is not None}


def api_version(db, q):
    d, messages = dossier_no(db, q), []
    global dit
    vrai, dit = dit, lambda *a: messages.append(" ".join(map(str, a)))
    try:
        code = remettre_version(db, d, str(q["chemin"]), int(q["numero"]), str(q["hash"]))
    finally:
        dit = vrai
    return {"messages": messages, "attention": bool(code)}


def api_supprimes(db, q):
    d = db.execute("SELECT * FROM dossiers WHERE id=?", (int(q["dossier"]),)).fetchone()
    if not d:
        raise Erreur("Dossier inconnu.")
    ss = {s["id"]: s for s in db.execute("SELECT id, genre, nom FROM sessions WHERE dossier=?", (d["id"],))}
    return {"fichiers": [{"chemin": c["chemin"], "quand": c["quand"], "session": c["session"],
                          "ia": ss[c["session"]]["nom"] if ss[c["session"]]["genre"] == "ia" else ""} for c in supprimes(db, d)]}


def api_retrouver(db, q):
    """Met les copies sans nom dans un dossier neuf, à côté des fichiers surveillés."""
    d = db.execute("SELECT * FROM dossiers WHERE id=?", (int(q["dossier"]),)).fetchone()
    if not d:
        raise Erreur("Dossier inconnu.")
    l = copies_de_cote(db)
    if not l:
        return {"messages": ["Rien à récupérer."]}
    vers, n, rates = sortir_copies(l, Path(d["chemin"]) / tr("Copies retrouvées"))
    return {"messages": [f"Copies mises dans {vers.name} : {n}. Rien n'a été remplacé.", *rates[:5]]}


def api_recuperer(db, q):
    d = db.execute("SELECT * FROM dossiers WHERE id=?", (int(q["dossier"]),)).fetchone()
    if not d:
        raise Erreur("Dossier inconnu.")
    return commande(cmd_recuperer, db, dossier=d["chemin"], fichiers=list(q["chemins"]))


LIRE = {"direct": api_direct, "comparer": api_comparer, "vivant": lambda db, q: {"pid": os.getpid()}, "apercu": api_apercu, "fichiers": api_fichiers, "versions": api_versions, "supprimes": api_supprimes, "etat": api_etat, "voir": api_voir, "explorer": api_explorer}
AGIR = {"retrouver": api_retrouver, "maj": api_maj, "soir": api_soir, "alerte": api_alerte, "repetition": api_repetition, "interdit": api_interdit, "annuler_histoire": api_annuler_histoire, "langue": api_langue, "defaire": api_defaire, "application": api_application, "brancher": api_brancher, "version": api_version, "theme": api_theme, "corriger": api_corriger, "double": api_double, "demarrage": api_demarrage, "jours": api_jours, "recuperer": api_recuperer, "ajouter": api_ajouter, "pause": api_pause, "annuler": api_annuler, "avant": api_avant}


class Page(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def repondre(self, code, corps, genre="application/json"):
        b = corps if isinstance(corps, bytes) else corps.encode() if isinstance(corps, str) else json.dumps(tr_tout(corps), ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", genre if isinstance(corps, bytes) else genre + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self' data:; font-src data:; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        try:
            self.end_headers()
            self.wfile.write(b)
        except ConnectionError:                 # la page s'est fermée avant la réponse : plus personne à qui répondre
            self.close_connection = True

    def permis(self):
        # l'adresse et la clé empêchent un site web ouvert ailleurs de commander l'outil
        port = self.server.server_address[1]
        return (self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
                and hmac.compare_digest(self.headers.get("X-Cle", "").encode(), CLE.encode()))

    def traiter(self, table, nom, q):
        if not self.permis():
            return self.repondre(403, {"erreur": "Cette adresse n'est plus bonne. Rouvre Rembobine."})
        if nom not in table:
            return self.repondre(404, {"erreur": "Inconnu"})
        db = None
        try:
            db = ouvrir()
            if table is AGIR:
                with VERROU:
                    res = table[nom](db, q)
            else:
                res = table[nom](db, q)
            self.repondre(200, res)
        except Erreur as e:
            self.repondre(400, {"erreur": str(e)})
        except sqlite3.DatabaseError as e:
            if est_abime(e):
                with VERROU:
                    db = rouvrir(db) if db else ouvrir()
                return self.repondre(500, {"erreur": "Le journal était abîmé. Il vient d'être réparé : réessaie."})
            self.repondre(500, {"erreur": f"Problème inattendu : {e}"})
        except Exception as e:
            self.repondre(500, {"erreur": f"Problème inattendu : {e}"})
        finally:
            if db:
                db.close()

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path in ("/icone.png", "/favicon.ico", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            return self.repondre(200, icone_png(), "image/png")     # sans clé : le navigateur la demande tout seul
        if u.path == "/":
            db = ouvrir()
            theme = theme_choisi(db)
            db.close()
            return self.repondre(200, HTML.replace('<html lang="fr">', f'<html lang="{LANGUE}" data-theme="{theme}">', 1).replace("EN={}", "EN=" + json.dumps(TEXTES_PAGE, ensure_ascii=False).replace("</", "<\\/") if LANGUE == "en" else "EN={}", 1), "text/html")
        self.traiter(LIRE, u.path.removeprefix("/api/"), {k: v[0] for k, v in parse_qs(u.query).items()})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            q = json.loads(self.rfile.read(min(n, 5_000_000)) or b"{}")
        except ValueError:
            return self.repondre(400, {"erreur": "Demande illisible"})
        self.traiter(AGIR, urlsplit(self.path).path.removeprefix("/api/"), q)


@@textes_page.py@@
HTML = r"""@@page.html@@"""


ETAT_FENETRE = {}


def icone_png():
    """La première image de l'icône de l'application (128 x 128), pour l'onglet du navigateur."""
    b = base64.b64decode(ICONE)
    return b[16:8 + int.from_bytes(b[12:16], "big")]


class Serveur(ThreadingHTTPServer):
    def server_bind(self):
        """Comme l'original, sans chercher le nom réseau de 127.0.0.1 : sur certains réseaux, ça bloque l'ouverture très longtemps."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def cmd_fenetre(db, a):
    db.close()                              # chaque partie ouvre le sien
    ecran = os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    Serveur.allow_reuse_address = os.name != "nt"
    try:
        serveur = Serveur(("127.0.0.1", a.port), Page)
    except OSError:
        serveur = Serveur(("127.0.0.1", 0), Page)
    port = serveur.server_address[1]
    arret = threading.Event()
    if (DEPOT / "rembobine.py").exists():
        installer_programme()                   # garde la copie fixe à jour
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    infos = {"port": port, "cle": CLE, "pid": os.getpid(), "par": getattr(a, "par", None) or os.environ.pop("REMBOBINE_PAR", "terminal"), "version": VERSION}
    ETAT_FENETRE.update(infos)
    for nom, contenu in (("fenetre.json", json.dumps(infos)), ("fenetre.pid", str(os.getpid()))):
        fd = os.open(DEPOT / nom, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(contenu)
    if (DEPOT / "demarrage.verrou").exists():
        (DEPOT / "demarrage.verrou").unlink()
    threading.Thread(target=veiller_double, args=(arret,), daemon=True).start()
    threading.Thread(target=veiller, args=(arret,), daemon=True).start()
    adresse = f"http://127.0.0.1:{port}/#{CLE}"
    dit(f"Rembobine est ouvert ici : {adresse}")
    if not ecran:
        dit(f"Serveur sans écran : sur ton ordinateur, lance d'abord\n  ssh -L {port}:127.0.0.1:{port} "
            "utilisateur@serveur\npuis ouvre l'adresse ci-dessus.")
    elif not a.sans_navigateur:
        ouvrir_page(infos)
    dit("Laisse cette invite ouverte. Ctrl+C pour arrêter.")
    try:
        serveur.serve_forever()
    finally:
        arret.set()
        try:
            if (DEPOT / "fenetre.pid").read_text() == str(os.getpid()):
                (DEPOT / "fenetre.pid").unlink()
                (DEPOT / "fenetre.json").unlink()
        except OSError:
            pass


SANS_RISQUE = {"surveiller", "fenetre", "appli", "quitter", "liste", "voir", "supprimes", "versions", "controles", "direct", "retrouver"}


def main(argv=None):
    double_clic = argv is None and len(sys.argv) == 1
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(encoding="utf-8", errors="replace")
    argv = en_francais(sys.argv[1:] if argv is None else argv)
    if not (DEPOT / "journal.db").exists():
        globals()["LANGUE"] = os.environ.get("REMBOBINE_LANGUE") or langue_systeme()
    elif "-h" in argv or "--help" in argv:
        ouvrir().close()
    ap = argparse.ArgumentParser(prog="rembobine", description=AIDE_EN if LANGUE == "en" else __doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("fenetre"); p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--sans-navigateur", action="store_true")
    p = sp.add_parser("supprimes"); p.add_argument("dossier", nargs="?")
    p.add_argument("--chercher", default=""); p.add_argument("--nombre", type=int, default=50)
    p = sp.add_parser("recuperer"); p.add_argument("dossier"); p.add_argument("fichiers", nargs="+")
    p.add_argument("--oui", action="store_true")
    p = sp.add_parser("service"); p.add_argument("dossiers", nargs="+")
    p = sp.add_parser("surveiller"); p.add_argument("dossiers", nargs="*")
    p.add_argument("--fond", action="store_true", help=argparse.SUPPRESS)
    p = sp.add_parser("lancer"); p.add_argument("--sans-copie", action="store_true"); p.add_argument("dossier"); p.add_argument("commande", nargs=argparse.REMAINDER)
    p = sp.add_parser("liste"); p.add_argument("--nombre", type=int, default=20)
    p = sp.add_parser("voir"); p.add_argument("session", type=int)
    p = sp.add_parser("annuler"); p.add_argument("session", type=int); p.add_argument("--fichier")
    p.add_argument("--forcer", action="store_true"); p.add_argument("--oui", action="store_true")
    p = sp.add_parser("avant"); p.add_argument("dossier"); p.add_argument("moment", nargs="+")
    p.add_argument("--seulement", metavar="SOUS_DOSSIER")
    p.add_argument("--oui", action="store_true")
    p = sp.add_parser("repetition"); p.add_argument("dossier", nargs="?"); p.add_argument("choix", nargs="?", choices=["oui", "non"])
    p = sp.add_parser("accepter"); p.add_argument("numero", type=int); p.add_argument("--tout", action="store_true"); p.add_argument("--oui", action="store_true")
    p = sp.add_parser("refuser"); p.add_argument("numero", type=int)
    p = sp.add_parser("direct"); p.add_argument("dossier", nargs="?"); p.add_argument("--fini", action="store_true", help=argparse.SUPPRESS)
    p = sp.add_parser("intouchable"); p.add_argument("chemin", nargs="?"); p.add_argument("--retirer", action="store_true")
    p = sp.add_parser("langue"); p.add_argument("choix", nargs="?", choices=LANGUES)
    p = sp.add_parser("double"); p.add_argument("chemin")
    p = sp.add_parser("reprendre"); p.add_argument("chemin")
    p = sp.add_parser("demarrage"); p.add_argument("choix", choices=["oui", "non"])
    sp.add_parser("application")
    sp.add_parser("appli", help=argparse.SUPPRESS).add_argument("--silencieux", action="store_true")
    sp.add_parser("quitter")
    sp.add_parser("mcp")
    sp.add_parser("crochet")
    p = sp.add_parser("brancher"); p.add_argument("ia", nargs="?", default="autre", choices=[*IAS, "autre"])
    p.add_argument("--retirer", action="store_true"); p.add_argument("--oui", action="store_true")
    p = sp.add_parser("controles"); p.add_argument("tache", nargs="?", type=int)
    p = sp.add_parser("versions"); p.add_argument("dossier"); p.add_argument("fichier")
    p.add_argument("--remettre", type=int, metavar="NUMERO")
    p = sp.add_parser("nettoyer"); p.add_argument("--jours", type=int, default=30)
    p = sp.add_parser("retrouver"); p.add_argument("--vers", metavar="DOSSIER"); p.add_argument("--numero", type=int, action="append")
    p = sp.add_parser("oublier"); p.add_argument("dossier"); p.add_argument("fichier")
    p.add_argument("--oui", action="store_true")
    a = ap.parse_args(argv or ["fenetre"])
    for essai in (1, 2):
        db = None
        try:
            if double_clic and (DEPOT / "journal.db").exists():
                ouvrir().close()                # choisit la langue
                if relayer():
                    return 0
            db = ouvrir()
            return globals()["cmd_" + a.cmd](db, a) or 0
        except sqlite3.DatabaseError as e:
            if not est_abime(e):
                raise
            try:
                if db:
                    db.close()              # Windows ne remplace pas un fichier ouvert
                reparer()
            except Erreur as x:
                dit(f"Erreur : {x}")
                return 2
            # surveiller ou lire : on reprend tout seul, personne n'est là pour relancer
            if essai == 2 or a.cmd not in SANS_RISQUE or getattr(a, "remettre", None):
                dit("Le journal était abîmé. Il vient d'être réparé : relance ta commande.")
                return 2
        except Erreur as e:
            dit(f"Erreur : {e}")
            if not argv and sys.stdin and sys.stdin.isatty():
                input(tr("Appuie sur Entrée pour fermer."))     # ouvert par double-clic
            return 2
        except KeyboardInterrupt:
            dit("\nArrêté.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
