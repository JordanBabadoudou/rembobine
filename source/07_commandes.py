# ---------------------------------------------------------------- commandes

def cmd_surveiller(db, a):
    for x in a.dossiers:
        d = trouver_dossier(db, x, creer=True)
        db.execute("DELETE FROM pauses WHERE dossier=?", (d["id"],))
    choisis = lambda: {trouver_dossier(db, x, creer=True)["id"] for x in a.dossiers}
    threading.Thread(target=veiller_double, args=(threading.Event(),), daemon=True).start()
    if not a.fond and not db.execute("SELECT 1 FROM dossiers").fetchone():
        raise Erreur("Aucun dossier choisi. Exemple : surveiller Documents")
    absents, signales, vus = set(), {}, set()
    db.close()
    db, journal = ouvrir_suivi()            # le double a pu réparer le journal depuis l'ouverture
    ids = choisis()
    for i in range(sys.maxsize):
        debut = time.time()
        if quel_journal() != journal:       # remplacé ou effacé par un autre programme
            db.close()
            db, journal = ouvrir_suivi()
            ids = choisis()
        try:
            un_tour(db, i, ids, absents, signales, vus)
        except sqlite3.DatabaseError as e:
            if not est_abime(e):
                raise
            while True:
                try:
                    rouvrir(db).close()
                    db, journal = ouvrir_suivi()
                    break
                except Erreur as x:         # un autre programme le retient : la surveillance ne doit pas s'arrêter pour ça
                    dit(f"Erreur : {x}")
                    time.sleep(5)
            ids = choisis()
            debut = time.time()             # la réparation a pu être longue : on reprend quand même tout de suite
        time.sleep(repos(debut))


def un_tour(db, i, choisis, absents, signales, vus):
    """Un passage de la surveillance dans le Terminal."""
    pauses = en_pause(db)
    # relu à chaque tour : un dossier ajouté dans la fenêtre est pris en compte
    for d in db.execute("SELECT * FROM dossiers").fetchall():
        if d["id"] in pauses or (choisis and d["id"] not in choisis):
            vus.discard(d["id"])
            continue
        try:
            trouves, ill = examiner(db, d, complet=d["id"] not in vus)
        except Erreur as e:
            if isinstance(e, DisquePlein):
                raise
            if d["id"] not in absents:
                dit(f"⚠ {e} J'attends son retour.")
                absents.add(d["id"])
            continue
        absents.discard(d["id"])
        if d["id"] not in vus:
            vus.add(d["id"])
            dit(f"Surveillance de {d['chemin']} (Ctrl+C pour arrêter)")
        annoncer(trouves)
        alerter(db, d, trouves)
        nouveaux = ill - signales.get(d["id"], set())
        if i % 5 == 0:                  # laisse le temps à une écriture de finir
            avertir_illisibles(nouveaux)
            signales[d["id"]] = ill
    entretien(db)


def cmd_lancer(db, a):
    cmd = a.commande[1:] if a.commande[:1] == ["--"] else a.commande
    if not cmd:
        raise Erreur("Il manque la commande. Exemple : lancer Documents -- claude")
    exe = shutil.which(cmd[0])
    if not exe:
        raise Erreur(f"Commande introuvable : {cmd[0]}")
    d = trouver_dossier(db, a.dossier, creer=True)
    dit("Copie de sécurité avant de commencer...")
    _, ill = examiner(db, d, complet=True)
    if ill:
        dit(f"⚠ {len(ill)} fichiers n'ont pas de copie à jour. Si l'IA les change, leur contenu actuel sera perdu :")
        for r in sorted(ill)[:10]:
            dit(f"  - {r}")
        if not a.sans_copie:
            try:
                d_accord = sys.stdin and sys.stdin.isatty() and oui("Lancer quand même ? (o/n) ")
            except EOFError:
                d_accord = False
            if not d_accord:
                raise Erreur("L'IA n'a pas été lancée. Libère de la place ou ferme ces fichiers, ou ajoute --sans-copie si tu acceptes de les risquer.")
    acceptes, arretee = set(ill), False
    sid = nouvelle_session(db, d, "ia", " ".join(cmd)[:80])
    dit(f"Session {sid} commencée.")
    p = subprocess.Popen([exe, *cmd[1:]], cwd=d["chemin"])
    while True:
        try:
            db.execute("UPDATE sessions SET vu=? WHERE id=?", (time.time(), sid))
            examiner(db, d, absent_ok=True, session=sid)
            if SANS_PLACE.get(d["id"], set()) - acceptes and not arretee:
                dit("⚠ Le disque se remplit : ce que fait l'IA n'est plus copié. Elle est arrêtée.")
                p.terminate()
                arretee = True
            p.wait(timeout=INTERVALLE)
            break
        except subprocess.TimeoutExpired:
            pass
        except KeyboardInterrupt:
            pass                            # Ctrl+C va à l'IA ; on note quand même la suite
        except BaseException:               # plus rien n'est noté : l'IA ne doit pas continuer seule
            p.terminate()
            raise
    _, ill = examiner(db, d, complet=True, absent_ok=True, session=sid)
    db.execute("UPDATE sessions SET fin=? WHERE id=?", (time.time(), sid))
    avertir_illisibles(ill)
    if ill:
        dit(f"\nSession {sid} terminée. Bilan incomplet : {len(ill)} fichiers ont pu changer sans copie.")
    else:
        dit(f"\nSession {sid} terminée. {bilan(db, sid)}")
    dit(f"Détails : voir {sid}     Tout annuler : annuler {sid}")
    return p.returncode or (1 if arretee else 0)


def resume_session(db, sid):
    """{chemin: (hash au début, hash à la fin, mode au début)} ; ignore ce qui revient au même."""
    res = {}
    for c in db.execute("SELECT * FROM changements WHERE session=? ORDER BY id", (sid,)):
        if c["chemin"] in res:
            res[c["chemin"]][1] = c["apres"]
        else:
            res[c["chemin"]] = [c["avant"], c["apres"], c["mode_avant"]]
    return res


def bilan(db, sid):
    n = compter(db, sid)
    return ", ".join(f"{v} {tr(k)}(s)" for k, v in n.items() if v) or "aucun changement"


GENRES = {"ia": "IA", "libre": "hors IA", "retour": "retour", "depart": "départ"}


def cmd_liste(db, a):
    dossiers = db.execute("SELECT * FROM dossiers").fetchall()
    if not dossiers:
        dit("Aucun dossier surveillé pour l'instant.")
    for d in dossiers:
        dit(d["chemin"])
        for s in reversed(db.execute("SELECT * FROM sessions WHERE dossier=? ORDER BY id DESC LIMIT ?",
                                     (d["id"], a.nombre)).fetchall()):
            detail = "" if s["genre"] == "depart" else f" : {bilan(db, s['id'])}"
            dit(f"  {s['id']:>4}  {heure(s['debut'])}  {tr(GENRES[s['genre']]):8} {s['nom'] if s['genre'] == 'ia' else tr(s['nom'])}{detail}")


def trouver_session(db, sid):
    s = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    if not s:
        raise Erreur(f"La session {sid} n'existe pas. Regarde avec : liste")
    return s, db.execute("SELECT * FROM dossiers WHERE id=?", (s["dossier"],)).fetchone()


def cmd_voir(db, a):
    trouver_session(db, a.session)
    res = resume_session(db, a.session)
    dep = deplaces(db, a.session, res)
    for r, (x, y, _) in sorted(res.items()):
        if r in dep:
            dit(f"{r} : déplacé vers {dep[r]}")
        if r in dep or r in dep.values():
            continue
        if x == y:
            dit(f"{r} : créé puis supprimé" if x is None else f"{r} : modifié puis remis pareil")
            continue
        dit(f"{r} : {verbe(x, y)}")
        if x and y:
            for l in expliquer(r, x, y):
                dit(f"    {l}")


def est_rembobine(f):
    """Ce programme ou un autre exemplaire de lui (celui du Bureau quand l'application tourne)."""
    try:
        if f.resolve() == Path(__file__).resolve():
            return True
        with open(f, "rb") as x:
            return '"""Rembobine : laisse une IA'.encode() in x.read(200)
    except OSError:
        return False


def cmd_annuler(db, a):
    s, d = trouver_session(db, a.session)
    if s["genre"] == "depart":
        raise Erreur("La copie de départ ne s'annule pas.")
    if s["genre"] == "ia" and s["fin"] is None and s["vu"] > time.time() - SESSION_VIVANTE:
        raise Erreur("Cette session est encore en cours. Arrête d'abord l'IA.")
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    etat = etat_actuel(db, d)
    touches = resume_session(db, a.session)
    if a.fichier:
        f = a.fichier.replace("\\", "/") if os.name == "nt" else a.fichier
        if f not in touches:
            raise Erreur(f"« {f} » n'a pas été touché pendant cette session.")
        dep = deplaces(db, a.session, touches)
        touches = {x: touches[x] for x in (f, dep.get(f)) if x}
    plan, conflits = {}, []
    for r, (debut, fin, mode) in touches.items():
        if not a.fichier and est_rembobine(Path(d["chemin"]) / r):
            continue                        # tout annuler ne ramène pas une vieille version de Rembobine
        if etat.get(r) == debut:
            continue                        # déjà comme avant
        if etat.get(r) != fin and not a.forcer:
            conflits.append(r)
        else:
            plan[r] = (debut, mode)
    for r in conflits:
        dit(f"  ⚠ {r} a encore changé depuis cette session : laissé tel quel (--forcer pour l'écraser)")
    if not plan:
        dit("Rien à annuler.")
        return 1 if conflits else 0
    if not confirmer(plan, etat, a.oui):
        dit("Rien n'a été changé.")
        return 1
    return restaurer(db, d, plan, f"annulation de la session {a.session}", ill) or (1 if conflits else 0)


def plan_avant(db, d, t, seulement=None):
    """Ce qu'il faudrait remettre pour retrouver le dossier comme à l'instant t."""
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    etat, plan = etat_actuel(db, d), {}
    for c in db.execute("SELECT * FROM changements WHERE dossier=? AND quand>=? ORDER BY id", (d["id"], t)):
        plan.setdefault(c["chemin"], (c["avant"], c["mode_avant"]))
    racine, ou = Path(d["chemin"]), (seulement or "").strip("/")
    # Rembobine ne se remplace pas lui-même par une vieille version
    return {r: v for r, v in plan.items() if etat.get(r) != v[0] and (not ou or sous(r, {ou}))
            and not est_rembobine(racine / r)}, etat, ill


def versions(db, d, chemin):
    """Toutes les versions connues d'un fichier, la plus récente en premier. Suit les renommages."""
    out, vus, borne = [], set(), None
    while chemin and chemin not in vus:
        vus.add(chemin)
        cs = [c for c in db.execute("SELECT * FROM changements WHERE dossier=? AND chemin=? ORDER BY id", (d["id"], chemin))
              if borne is None or c["id"] <= borne]
        if cs and cs[0]["avant"]:
            f = db.execute("SELECT fin FROM sessions WHERE dossier=? AND genre='depart'", (d["id"],)).fetchone()
            out.append({"hash": cs[0]["avant"], "quand": f["fin"] if f else cs[0]["quand"], "nom": chemin, "depart": True})
        out += [{"hash": c["apres"], "quand": c["quand"], "nom": chemin, "depart": False} for c in cs if c["apres"]]
        o = db.execute("SELECT * FROM changements WHERE dossier=? AND deplace=? ORDER BY id DESC", (d["id"], chemin)).fetchone()
        chemin, borne = (o["chemin"], o["id"]) if o else (None, None)
    out.sort(key=lambda v: v["quand"])
    net = []
    for v in out:                               # deux versions de suite identiques n'en font qu'une
        if not net or net[-1]["hash"] != v["hash"]:
            net.append(v)
    return [{**v, "numero": k + 1} for k, v in enumerate(net)][::-1]


def remettre_version(db, d, chemin, numero, h=None):
    v = next((v for v in versions(db, d, chemin) if v["numero"] == numero and h in (None, v["hash"])), None)
    if not v:
        raise Erreur("Cette version n'existe pas, ou l'historique vient de changer. Regarde la liste à nouveau.")
    _, ill = examiner(db, d, absent_ok=True)
    e = db.execute("SELECT hash,mode FROM etat WHERE dossier=? AND chemin=?", (d["id"], chemin)).fetchone()
    if e and e["hash"] == v["hash"]:
        dit("Le fichier est déjà comme ça.")
        return 0
    m = e or db.execute("SELECT mode_avant mode FROM changements WHERE dossier=? AND chemin=? AND avant IS NOT NULL "
                        "ORDER BY id DESC", (d["id"], chemin)).fetchone()
    return restaurer(db, d, {chemin: (v["hash"], m["mode"] if m else None)},
                     f"version de {heure(v['quand'], '%H:%M:%S')} remise : {chemin.rsplit('/', 1)[-1]}", ill)


def cmd_versions(db, a):
    d = trouver_dossier(db, a.dossier)
    f = a.fichier.replace("\\", "/") if os.name == "nt" else a.fichier
    if a.remettre is not None:
        return remettre_version(db, d, f, a.remettre)
    l = versions(db, d, f)
    if not l:
        raise Erreur("Aucune ancienne version de ce fichier. Donne son chemin dans le dossier, par exemple Factures/a.txt")
    e = etat_actuel(db, d).get(f)
    for v in l:
        dit(f"  {v['numero']:>3}  {heure(v['quand'])}  {tr('copie de départ') if v['depart'] else v['nom']}"
            + (tr("   <- actuelle") if v["hash"] == e else ""))
    dit("Pour en remettre une : ajoute --remettre NUMERO")


def cmd_avant(db, a):
    d = trouver_dossier(db, a.dossier)
    instant = getattr(a, "instant", None)
    brut = heure(instant) if instant else " ".join(a.moment)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
        try:
            t = datetime.strptime(brut, fmt)
            break
        except ValueError:
            t = None
    if t is None:
        raise Erreur("Heure non comprise. Exemples : 14:31 ou 2026-12-24 14:31")
    if "-" not in brut:
        t = datetime.combine(datetime.now().date(), t.time())
    t = instant or t.timestamp()
    if t > time.time():
        raise Erreur("Cette heure n'est pas encore passée. Pour hier, donne aussi la date.")
    depart = db.execute("SELECT fin FROM sessions WHERE dossier=? AND genre='depart'", (d["id"],)).fetchone()
    limite = max([depart["fin"]] if depart else [0])
    vieux = db.execute("SELECT value FROM meta WHERE cle=?", (f"purge{d['id']}",)).fetchone()
    if vieux:
        limite = max(limite, vieux["value"])
    if t < limite:
        raise Erreur(f"L'historique de ce dossier commence le {heure(limite)}.")
    plan, etat, ill = plan_avant(db, d, t, getattr(a, "seulement", None))
    if not plan:
        dit("Le dossier est déjà comme à cette heure-là.")
        return 0
    dit(f"{getattr(a, 'seulement', None) or 'Tout le dossier'} va revenir au {heure(t)}, y compris ton propre travail fait depuis :")
    if not confirmer(plan, etat, a.oui):
        dit("Rien n'a été changé.")
        return 1
    return restaurer(db, d, plan, f"retour au {heure(t)}", ill)


def supprimes(db, dossier):
    return db.execute("SELECT * FROM changements WHERE id IN (SELECT max(id) FROM changements WHERE dossier=? "
                      "GROUP BY chemin) AND apres IS NULL AND deplace IS NULL AND avant IS NOT NULL ORDER BY id DESC",
                      (dossier["id"],)).fetchall()


def cmd_supprimes(db, a):
    ds = [trouver_dossier(db, a.dossier)] if a.dossier else db.execute("SELECT * FROM dossiers").fetchall()
    for d in ds:
        dit(d["chemin"])
        l = [c for c in supprimes(db, d) if a.chercher.lower() in c["chemin"].lower()]
        for c in l[:a.nombre]:
            dit(f"  {heure(c['quand'])}  {c['chemin']}")
        if len(l) > a.nombre:
            dit(f"  ... et {len(l) - a.nombre} autres (--nombre pour en voir plus)")
        if not l:
            dit("  aucun fichier supprimé")


def cmd_recuperer(db, a):
    d = trouver_dossier(db, a.dossier)
    _, ill = examiner(db, d, absent_ok=True)
    voulus = {(f.replace("\\", "/") if os.name == "nt" else f).rstrip("/") for f in a.fichiers}
    plan = {c["chemin"]: (c["avant"], c["mode_avant"]) for c in supprimes(db, d) if sous(c["chemin"], voulus)}
    if not plan:
        raise Erreur("Aucun fichier supprimé ne correspond. Regarde avec : supprimes")
    if not confirmer(plan, {}, a.oui):
        dit("Rien n'a été changé.")
        return 1
    return restaurer(db, d, plan, f"récupération de {len(plan)} fichier(s) supprimé(s)", ill)


def cmd_service(db, a):
    if not sys.platform.startswith("linux"):
        raise Erreur("Cette commande est pour les serveurs Linux avec systemd.")
    for x in a.dossiers:
        dit(f"# dossier surveillé : {trouver_dossier(db, x, creer=True)['chemin']}")
    def q(x):
        return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'
    import getpass
    dit(f"""# 1. Enregistre ce texte dans /etc/systemd/system/rembobine.service
# 2. sudo systemctl daemon-reload && sudo systemctl enable --now rembobine
# 3. Vérifie : systemctl status rembobine
[Unit]
Description=Rembobine, surveillance des fichiers

[Service]
User={getpass.getuser()}
Environment={q("REMBOBINE_DEPOT=" + str(DEPOT)).replace("$$", "$")}
ExecStart={q(sys.executable)} {q(Path(__file__).resolve())} surveiller
Restart=on-failure
RestartSec=60
Nice=10

[Install]
WantedBy=multi-user.target""")


def ramasser(db):
    """Efface les copies dont plus rien n'a besoin."""
    db.execute("DELETE FROM dates WHERE hash NOT IN (SELECT hash FROM etat UNION SELECT avant FROM changements "
               "WHERE avant IS NOT NULL UNION SELECT apres FROM changements WHERE apres IS NOT NULL)")
    db.execute("DELETE FROM de_cote WHERE jusqua<?", (time.time(),))
    utiles = hashs_utiles(db) | {l[0] for l in db.execute("SELECT hash FROM de_cote")}
    for p in DEPOT.glob("journal.*.abime-*"):       # gardés aussi longtemps que les copies qu'ils aident à nommer
        if p.stat().st_mtime < time.time() - DE_COTE:
            p.unlink(missing_ok=True)
    n = octets = 0
    for p in (DEPOT / "objets").glob("*/*"):
        if p.name not in utiles:
            octets += p.stat().st_size
            db.execute("INSERT OR IGNORE INTO a_effacer VALUES(?)", (p.name,))
            p.unlink()
            n += 1
    return n, octets


def alleger(db):
    """Gros fichiers : après une heure, garde le début et la fin de chaque session, pas chaque étape."""
    lignes = db.execute("SELECT * FROM changements WHERE quand<? ORDER BY dossier,chemin,id",
                        (time.time() - 3600,)).fetchall()
    bornes = [l[0] for l in db.execute("SELECT depart FROM taches")]
    for x, y in zip(lignes, lignes[1:]):
        if any(x["id"] <= b < y["id"] for b in bornes):
            continue                        # point de départ d'un contrôle : à garder
        if (x["session"], x["chemin"]) != (y["session"], y["chemin"]) or None in (x["avant"], x["apres"], y["apres"]):
            continue
        o = objet(x["apres"])
        if o.exists() and o.stat().st_size > LOURD:
            debut = db.execute("SELECT avant,mode_avant FROM changements WHERE id=?", (x["id"],)).fetchone()
            db.execute("UPDATE changements SET avant=?,mode_avant=? WHERE id=?", (*debut, y["id"]))
            db.execute("DELETE FROM changements WHERE id=?", (x["id"],))


def entretien(db):
    """Une fois par heure : allège, puis efface ce qui dépasse la durée choisie."""
    if time.time() - float(reglage(db, "entretien", "0")) < 3600:
        return
    regler(db, "entretien", time.time())
    sauver_journal(db)
    for rep in db.execute("SELECT * FROM repetitions WHERE statut='encours' AND debut<?", (time.time() - 14 * 86400,)).fetchall():
        finir_repetition(db, rep, "jetee")      # une copie que l'IA n'a jamais fait vérifier
    with Transaction(db):
        alleger(db)
        ramasser(db)
    jours = int(reglage(db, "jours", str(JOURS)))
    if jours:
        nettoyer(db, jours)


def dossier_double(db):
    base = reglage(db, "double")
    return Path(base) / "Rembobine-double" / reglage(db, "id") if base else None


def copie_saine(db, h):
    """La copie locale, ou celle du double si la première est absente ou abîmée."""
    dd = dossier_double(db)
    for o in (objet(h), dd / "objets" / h[:2] / h if dd else None):
        try:
            if o and o.is_file() and empreinte(o) == h:
                return o
        except OSError:
            pass
    raise Erreur("la copie de sécurité est absente ou abîmée")


def choisir_double(db, chemin):
    p = Path(chemin).expanduser().resolve()
    if not p.is_dir():
        raise Erreur(f"Dossier introuvable : {p}")
    if p == DEPOT or DEPOT in p.parents:
        raise Erreur("Le double doit être ailleurs que les copies principales.")
    for d in db.execute("SELECT chemin FROM dossiers"):
        q = Path(d[0])
        if p == q or q in p.parents:
            raise Erreur(f"Impossible : cet endroit est dans un dossier surveillé ({q}).")
    try:
        (p / "Rembobine-double" / reglage(db, "id") / "objets").mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise Erreur(f"Impossible d'écrire à cet endroit : {e}")
    regler(db, "double", p)
    regler(db, "double_ok", 0)
    return p.stat().st_dev == DEPOT.stat().st_dev


def synchroniser(db):
    """Met le double à jour. N'y efface que ce qui a été nettoyé ou oublié exprès :
    si les copies principales disparaissent, le double reste entier."""
    dd = dossier_double(db)
    if not dd or dd == DEPOT:
        return
    if not (dd / "objets").is_dir():
        raise Erreur("Double absent (disque débranché ?)")
    for vieux in dd.glob("*.tmp"):
        if vieux.stat().st_mtime < time.time() - 86400:
            vieux.unlink()
    marque = f"{os.getpid()}-{secrets.token_hex(3)}.tmp"     # deux Rembobine peuvent tourner ensemble
    tmp, copie = dd / f"journal-{marque}", dd / f"copie-{marque}"
    photo = sqlite3.connect(tmp)
    try:
        db.backup(photo)
        utiles = {l[0] for l in photo.execute("SELECT hash FROM etat UNION SELECT avant FROM changements "
                                              "UNION SELECT apres FROM changements UNION SELECT avant FROM rep_fichiers UNION SELECT apres FROM rep_fichiers") if l[0]}
        efface = {l[0] for l in photo.execute("SELECT hash FROM a_effacer")} - utiles
    finally:
        photo.close()
    deja = {p.name for p in (dd / "objets").glob("*/*")}
    for h in utiles - deja:
        o = objet(h)
        if not o.exists():
            continue
        if shutil.disk_usage(dd).free - o.stat().st_size < RESERVE:
            raise Erreur("Le disque du double est plein.")
        cible = dd / "objets" / h[:2] / h
        cible.parent.mkdir(exist_ok=True)
        shutil.copyfile(o, copie)
        os.replace(copie, cible)
    os.replace(tmp, dd / "journal.db")
    for h in efface:
        o = dd / "objets" / h[:2] / h
        if o.exists():
            o.unlink()
    db.executemany("DELETE FROM a_effacer WHERE hash=?", [(h,) for h in efface])
    regler(db, "double_ok", time.time())


def cmd_double(db, a):
    meme = choisir_double(db, a.chemin)
    synchroniser(db)
    dit(f"Double à jour dans {dossier_double(db)}")
    if meme:
        dit("⚠ C'est le même disque que les copies principales : si ce disque meurt, tout est perdu.")


def cmd_reprendre(db, a):
    """Ramène l'historique depuis un double, si les copies principales ont été perdues."""
    if db.execute("SELECT 1 FROM dossiers").fetchone():
        raise Erreur("Il y a déjà un historique ici. Rien n'a été changé.")
    p = Path(a.chemin).expanduser().resolve()
    trouves = [x.parent for x in (p, *p.glob("*"), *p.glob("Rembobine-double/*")) for x in [x / "journal.db"] if x.is_file()]
    if not trouves:
        raise Erreur(f"Aucun double trouvé dans {p}")
    source = max(trouves, key=lambda x: (x / "journal.db").stat().st_mtime)
    dit(f"Reprise depuis {source}...")
    (DEPOT / A_TRIER).touch()               # le journal du double ne connaît pas toutes les copies d'ici
    shutil.copytree(source / "objets", DEPOT / "objets", dirs_exist_ok=True)
    src = sqlite3.connect(source / "journal.db")
    src.backup(db)
    src.close()
    db.executescript(SCHEMA)                # le double peut venir d'une version plus ancienne
    mettre_de_cote(db)
    dit("Historique repris. Regarde avec : liste, ou supprimes")


def fichier_demarrage():
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents/ca.rembobine.surveillance.plist"
    if os.name == "nt":
        return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Rembobine.vbs"
    return Path.home() / ".config/autostart/rembobine.desktop"


def demarrage(actif):
    """Lance la surveillance, sans fenêtre, à chaque ouverture de session."""
    f, script = fichier_demarrage(), DEPOT / "rembobine.py"
    mac = sys.platform == "darwin"
    cible = f"gui/{os.getuid()}" if mac else ""
    if mac and f.exists():
        subprocess.run(["launchctl", "bootout", cible, str(f)], capture_output=True)
    if not actif:
        if f.exists():
            f.unlink()
        return
    installer_programme()       # à part : sur Mac, un programme de fond n'a pas toujours le droit de lire le Bureau
    f.parent.mkdir(parents=True, exist_ok=True)
    if mac:
        app = appli_mac()
        f.write_bytes(plistlib.dumps({
            "Label": "ca.rembobine.surveillance", "RunAtLoad": True,
            "ProgramArguments": ["/bin/sh", "-c", f"touch {shlex.quote(str(DEPOT / 'silencieux'))}; "
                                 f"/usr/bin/open -gj {shlex.quote(str(app))}"]} if app.exists() else {
            "Label": "ca.rembobine.surveillance", "RunAtLoad": True, "ThrottleInterval": 60,
            "KeepAlive": {"SuccessfulExit": False}, "ProcessType": "Background",
            "ProgramArguments": [sys.executable, str(script), "surveiller", "--fond"],
            "EnvironmentVariables": {"REMBOBINE_DEPOT": str(DEPOT)},
            "StandardOutPath": str(DEPOT / "surveillance.log"), "StandardErrorPath": str(DEPOT / "surveillance.log")}))
        r = subprocess.run(["launchctl", "bootstrap", cible, str(f)], capture_output=True, text=True)
        if r.returncode:
            raise Erreur(f"Le Mac a refusé le démarrage automatique : {r.stderr.strip()}")
    elif os.name == "nt":
        exe = Path(sys.executable).with_name("pythonw.exe")
        ligne = f'"{exe if exe.exists() else sys.executable}" "{script}" surveiller --fond'.replace('"', '""')
        f.write_text(f'CreateObject("WScript.Shell").Run "{ligne}", 0, False\n', encoding="utf-16")
    else:
        f.write_text(f'[Desktop Entry]\nType=Application\nName=Rembobine\n'
                     f'Exec="{sys.executable}" "{script}" surveiller --fond\n', encoding="utf-8")


def cmd_demarrage(db, a):
    demarrage(a.choix == "oui")
    dit("Démarrage automatique activé." if a.choix == "oui" else "Démarrage automatique désactivé.")


def nettoyer(db, jours):
    t = time.time() - jours * 86400
    with Transaction(db):
        for d in db.execute("SELECT DISTINCT dossier FROM changements WHERE quand<?", (t,)).fetchall():
            db.execute("REPLACE INTO meta VALUES(?,?)", (f"purge{d[0]}", t))
        db.execute("DELETE FROM changements WHERE quand<?", (t,))
        db.execute("DELETE FROM sessions WHERE genre<>'depart' AND vu<? AND id NOT IN "
                   "(SELECT session FROM changements)", (t,))
        db.execute("DELETE FROM demandes WHERE quand<?", (t,))
        db.execute("DELETE FROM taches WHERE debut<? AND id NOT IN (SELECT tache FROM repetitions WHERE statut IN ('encours','attente'))", (t,))
        return ramasser(db)


def cmd_nettoyer(db, a):
    if a.jours < 1:
        raise Erreur("Il faut garder au moins 1 jour.")
    n, o = nettoyer(db, a.jours)
    dit(f"{n} copie(s) effacée(s), {o / 1e6:.1f} Mo libérés.")


def deviner_type(o):
    """L'extension d'une copie sans nom, d'après son début."""
    with open(o, "rb") as x:
        b = x.read(4096)
    for debut, ext in ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG", ".png"), (b"GIF8", ".gif"), (b"%PDF", ".pdf"), (b"{\\rtf", ".rtf"), (b"\x1f\x8b", ".gz"),
                       (b"ID3", ".mp3"), (b"SQLite format 3", ".db"), (b"\xd0\xcf\x11\xe0", ".doc")):
        if b.startswith(debut):
            return ext
    if b[4:8] == b"ftyp":
        return ".heic" if b[8:12] in (b"heic", b"heix", b"mif1") else ".mov" if b[8:12] == b"qt  " else ".mp4"
    if b.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(o) as z:
                l = z.namelist()
            return next((e for d, e in (("word/", ".docx"), ("xl/", ".xlsx"), ("ppt/", ".pptx")) if any(n.startswith(d) for n in l)), ".zip")
        except (zipfile.BadZipFile, OSError):
            return ".zip"
    try:
        b.decode("utf-8") if len(b) < 4096 else b[:4000].decode("utf-8", "strict" if b[:4000].isascii() else "ignore")
        return ".txt" if b"\0" not in b else ".bin"
    except UnicodeDecodeError:
        return ".bin"


def noms_perdus():
    """{copie: chemin complet}, d'après ce qui se lit encore dans les journaux abîmés."""
    noms = {}
    for f in sorted([*DEPOT.glob("journal.db.abime-*"), *DEPOT.glob("journal.sauve.abime-*")], reverse=True):
        try:
            db = sqlite3.connect(f)
        except sqlite3.Error:
            continue
        try:
            racines = {}
            for table, h in (("dossiers", None), ("changements", "apres"), ("changements", "avant"), ("etat", "hash"), ("dates", "hash")):
                for sens in ("", " ORDER BY rowid DESC"):       # une page abîmée arrête la lecture : on repart de l'autre bout
                    if table == "dates" and sens:
                        continue
                    try:
                        if h is None:
                            for i, c in db.execute(f"SELECT id, chemin FROM dossiers{sens}"):
                                racines[i] = c
                        else:
                            for d, c, x in db.execute(f"SELECT dossier, chemin, {h} FROM {table} WHERE {h} IS NOT NULL{sens}"):
                                if isinstance(c, str) and isinstance(x, str):
                                    noms.setdefault(x, (racines.get(d) or "", c))
                    except (sqlite3.Error, ValueError, TypeError):
                        pass
        finally:
            db.close()
    return noms


def copies_de_cote(db):
    """Les copies que le journal ne connaît plus, avec leur nom quand il se lit encore."""
    noms, utiles, l = noms_perdus(), hashs_utiles(db), []
    for x in db.execute("SELECT hash, jusqua FROM de_cote WHERE jusqua>=?", (time.time(),)).fetchall():
        o = objet(x["hash"])
        if x["hash"] in utiles or not o.is_file():
            continue
        s, (racine, chemin) = o.stat(), noms.get(x["hash"], ("", ""))
        l.append({"hash": x["hash"], "quand": s.st_mtime, "taille": s.st_size, "racine": racine, "chemin": chemin, "jusqua": x["jusqua"],
                  "type": Path(chemin).suffix if chemin else deviner_type(o)})
    l.sort(key=lambda x: (x["quand"], x["hash"]), reverse=True)
    return [{**x, "numero": i} for i, x in enumerate(l, 1)]


def sortir_copies(l, vers):
    """Recopie dans un dossier, sans jamais rien remplacer."""
    vers = Path(vers).expanduser().resolve()
    if vers == DEPOT or DEPOT in vers.parents:
        raise Erreur("Choisis un dossier à toi, pas celui de Rembobine.")
    vers.mkdir(parents=True, exist_ok=True)
    n, rates = 0, []
    for x in l:
        p = x["chemin"].replace("\\", "/").split("/") if x["chemin"] else [tr("sans nom") + time.strftime(" %Y-%m-%d %Hh%M", time.localtime(x["quand"])) + f" {x['hash'][:6]}{x['type']}"]
        if any(m in ("", ".", "..") or ":" in m and os.name == "nt" for m in p):    # un journal abîmé peut contenir n'importe quoi
            p = [f"{tr('sans nom')} {x['hash'][:12]}{x['type'] if x['type'].isascii() and '/' not in x['type'] else ''}"]
        cible, k = vers.joinpath(*p), 2
        try:
            if vers not in (cible.parent.resolve() / "x").parents:
                raise Erreur("mène hors du dossier choisi")
            if empreinte(objet(x["hash"])) != x["hash"]:
                raise Erreur("la copie de sécurité est absente ou abîmée")
            cible.parent.mkdir(parents=True, exist_ok=True)
            base = cible
            while cible.exists() or cible.is_symlink():
                if cible.is_file() and empreinte(cible) == x["hash"]:
                    break                       # déjà sorti une première fois
                cible, k = base.with_name(f"{base.stem} ({k}){base.suffix}"), k + 1
            else:
                with open(objet(x["hash"]), "rb") as a, open(cible, "xb") as b:
                    shutil.copyfileobj(a, b)
            n += 1
        except (OSError, Erreur) as e:
            rates.append(f"{x['chemin'] or x['hash'][:12]} : {e}")
    return vers, n, rates


def cmd_retrouver(db, a):
    l = copies_de_cote(db)
    if a.numero:
        inconnus = [n for n in a.numero if n not in {x["numero"] for x in l}]
        if inconnus:
            raise Erreur(f"Pas de copie numéro {inconnus[0]}. Regarde avec : retrouver")
        l = [x for x in l if x["numero"] in a.numero]
    if not l:
        dit("Aucune copie mise de côté. C'est normal : il n'y en a qu'après un journal abîmé ou effacé.")
        return 0
    if a.vers:
        vers, n, rates = sortir_copies(l, a.vers)
        dit(f"Copies mises dans {vers} : {n}. Rien n'a été remplacé.")
        for x in rates:
            dit(f"  ⚠ {x}")
        return 1 if rates else 0
    dit(f"Copies que le journal ne connaît plus : {len(l)}")
    for x in l:
        nom = x["chemin"] or f"({tr('sans nom')}) {x['type']}"
        print(f"  {x['numero']:>4}  {heure(x['quand'])}  {lisible(x['taille']):>9}  {nom}", flush=True)
    dit(f"Gardées jusqu'au {heure(min(x['jusqua'] for x in l), '%Y-%m-%d')}. Pour les reprendre : retrouver --vers DOSSIER (ou --numero N)")
    return 0


def lisible(n):
    for u in ("o", "Ko", "Mo", "Go"):
        if n < 1000 or u == "Go":
            return f"{n:.0f} {u.replace('o', 'B') if LANGUE == 'en' else u}"
        n /= 1000


def cmd_oublier(db, a):
    d = trouver_dossier(db, a.dossier)
    f = a.fichier.replace("\\", "/") if os.name == "nt" else a.fichier
    if (Path(d["chemin"]) / f).exists():
        raise Erreur("Ce fichier existe encore. Supprime-le d'abord, sinon il serait recopié.")
    if not a.oui:
        try:
            if not oui(f"Effacer pour toujours l'historique de « {f} » ? (o/n) "):
                return 1
        except EOFError:
            return 1
    perdus = [x["hash"] for x in copies_de_cote(db) if (x["racine"], x["chemin"]) == (d["chemin"], f)]
    with Transaction(db):
        db.executemany("DELETE FROM de_cote WHERE hash=?", [(h,) for h in perdus])
        db.execute("DELETE FROM de_cote WHERE hash IN (SELECT hash FROM etat WHERE dossier=:d AND chemin=:f UNION SELECT avant FROM changements "
                   "WHERE dossier=:d AND chemin=:f UNION SELECT apres FROM changements WHERE dossier=:d AND chemin=:f)", {"d": d["id"], "f": f})
        db.execute("DELETE FROM dates WHERE dossier=? AND chemin=?", (d["id"], f))
        n = db.execute("DELETE FROM changements WHERE dossier=? AND chemin=?", (d["id"], f)).rowcount
        n += db.execute("DELETE FROM etat WHERE dossier=? AND chemin=?", (d["id"], f)).rowcount
        n += len(perdus)
        if n:
            ramasser(db)
    if n:
        try:
            synchroniser(db)
        except (Erreur, OSError) as e:
            dit(f"⚠ Pas encore effacé du double : {e} Ce sera fait dès qu'il sera rebranché.")
    dit("Historique effacé." if n else "Aucun historique pour ce fichier.")


