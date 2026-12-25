# ---------------------------------------------------------------- dossiers et sessions

def trouver_dossier(db, chemin, creer=False):
    p = Path(chemin).expanduser().resolve()
    lignes = db.execute("SELECT * FROM dossiers").fetchall()
    for l in lignes:
        if Path(l["chemin"]) == p:
            return l
    if not creer:
        raise Erreur(f"Ce dossier n'est pas surveillé : {p}")
    if not p.is_dir():
        raise Erreur(f"Dossier introuvable : {p}")
    if p == DEPOT or p in DEPOT.parents or DEPOT in p.parents:
        raise Erreur(f"Impossible : les copies de sécurité ({DEPOT}) seraient dans le dossier surveillé.\n"
                     "Choisis un dossier plus précis, par exemple Documents.")
    for l in lignes:
        q = Path(l["chemin"])
        if q in p.parents or p in q.parents:
            raise Erreur(f"Ce dossier chevauche un dossier déjà surveillé : {q}")
    db.execute("INSERT INTO dossiers(chemin) VALUES(?)", (str(p),))
    return trouver_dossier(db, p)


def nouvelle_session(db, dossier, genre, nom):
    t = time.time()
    return db.execute("INSERT INTO sessions(dossier,genre,nom,debut,vu) VALUES(?,?,?,?,?)",
                      (dossier["id"], genre, nom, t, t)).lastrowid


def session_courante(db, dossier, trouves=()):
    t = time.time()
    s = db.execute("SELECT id FROM sessions WHERE dossier=? AND genre IN ('ia','retour') AND fin IS NULL AND vu>? "
                   "ORDER BY id DESC", (dossier["id"], t - SESSION_VIVANTE)).fetchone()
    if s:
        return s["id"]
    s = db.execute("SELECT * FROM sessions WHERE dossier=? ORDER BY id DESC", (dossier["id"],)).fetchone()
    suite = False
    if s and s["genre"] == "libre" and s["vu"] > t - PAUSE_LIBRE:
        # créer un fichier puis l'abîmer ne doit pas former un seul bloc : sinon tout annuler l'enlèverait
        deja = {r for r, (a, b, _) in resume_session(db, s["id"]).items() if a and b}
        suite = s["vu"] > t - RAFALE or all(a and b and r in deja for r, a, b, *_ in trouves)
    if suite:
        db.execute("UPDATE sessions SET vu=? WHERE id=?", (t, s["id"]))
        return s["id"]
    return nouvelle_session(db, dossier, "libre", "changements hors session IA")


