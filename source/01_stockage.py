# ---------------------------------------------------------------- stockage

def ouvrir_journal():
    db = sqlite3.connect(DEPOT / "journal.db", timeout=600, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        db.execute("SELECT count(*) FROM (SELECT 1 FROM changements ORDER BY id DESC LIMIT 5)").fetchone()
    except sqlite3.DatabaseError:
        db.close()
        raise
    return db


A_TRIER = "copies-a-mettre-de-cote"


def hashs_utiles(db):
    """Les copies dont le journal a encore besoin."""
    utiles = {l[0] for l in db.execute(
        "SELECT hash FROM etat UNION SELECT avant FROM changements UNION SELECT apres FROM changements "
        "UNION SELECT avant FROM rep_fichiers UNION SELECT apres FROM rep_fichiers")}
    if any(l[0] for l in db.execute("SELECT count(*) FROM repetitions WHERE statut='encours'")):
        utiles |= {v[0] for l in db.execute("SELECT base FROM repetitions WHERE statut='encours'") for v in json.loads(l[0]).values()}
    return utiles


def mettre_de_cote(db):
    """Le journal réparé ne connaît pas toutes les copies. Celles-là sont peut-être les plus précieuses : on les garde."""
    utiles, jusqua = hashs_utiles(db), time.time() + DE_COTE
    l = [(p.name, jusqua) for p in (DEPOT / "objets").glob("*/*") if p.name not in utiles]
    with Transaction(db):
        db.executemany("INSERT OR IGNORE INTO de_cote VALUES(?,?)", l)
    (DEPOT / A_TRIER).unlink(missing_ok=True)
    if l:
        dit(f"{len(l)} copies que le journal ne connaît plus sont gardées 30 jours.")


def est_abime(e):
    """Cette erreur vient-elle d'un journal abîmé ? (et pas d'un journal occupé, ou d'un disque plein)"""
    return isinstance(e, sqlite3.DatabaseError) and any(x in str(e) for x in ("malformed", "not a database"))


def journal_sain(f):
    db = sqlite3.connect(f, timeout=60)
    try:
        return db.execute("PRAGMA integrity_check(1)").fetchone()[0] == "ok"
    except sqlite3.OperationalError as e:
        if est_abime(e):
            return False
        raise
    except sqlite3.DatabaseError:
        return False
    finally:
        db.close()


def quel_journal():
    """Change quand le journal est remplacé : un programme déjà ouvert doit alors le rouvrir."""
    try:
        s = os.stat(DEPOT / "journal.db")
        return s.st_dev, s.st_ino
    except OSError:
        return None


def reparer():
    """Répare le journal s'il est abîmé ou disparu. Un seul programme à la fois, et jamais deux fois de suite."""
    verrou, journal = DEPOT / "reparation.verrou", DEPOT / "journal.db"
    for _ in range(600):
        try:
            os.close(os.open(verrou, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            break
        except FileExistsError:
            try:
                if time.time() - verrou.stat().st_mtime > 300:      # laissé par un programme tué
                    verrou.unlink()
            except FileNotFoundError:
                pass
            time.sleep(.1)
    else:
        raise Erreur("Une autre réparation du journal est en cours. Réessaie dans un instant.")
    try:
        if journal.exists() and journal_sain(journal):
            return False                    # un autre programme vient de le faire
        reparer_journal()
        return True
    finally:
        verrou.unlink(missing_ok=True)


A_REPRENDRE = "dossiers-a-reprendre.json"


def dossiers_a_reprendre():
    """Sans sauvegarde, on relit au moins la liste des dossiers : repartir à neuf sans rien surveiller serait pire."""
    l = []
    for n in ("journal.db", "journal.sauve"):
        if not l and (DEPOT / n).exists():
            db = sqlite3.connect(DEPOT / n)
            try:
                for x in db.execute("SELECT chemin FROM dossiers"):
                    if isinstance(x[0], str) and Path(x[0]).is_absolute():
                        l.append(x[0])
            except (sqlite3.Error, ValueError):
                pass
            finally:
                db.close()
    if l:
        (DEPOT / A_REPRENDRE).write_text(json.dumps(sorted(set(l))), encoding="utf-8")


def reprendre_dossiers(db):
    f = DEPOT / A_REPRENDRE
    for x in json.loads(f.read_text(encoding="utf-8")):
        if Path(x).is_dir():
            trouver_dossier(db, x, creer=True)
    f.unlink(missing_ok=True)


def deplacer(a, b):
    """Windows refuse de déplacer un fichier ouvert : on laisse aux autres le temps de le fermer."""
    for reste in range(50, -1, -1):
        try:
            return os.replace(a, b)
        except PermissionError:
            if os.name != "nt":
                raise
            if not reste:
                raise Erreur("Le journal est abîmé, mais un autre programme l'utilise encore. Ferme les autres fenêtres de Rembobine et réessaie.")
            time.sleep(.1)


def reparer_journal():
    """Journal abîmé ou disparu : on le met de côté et on repart de la sauvegarde de la dernière heure."""
    t = time.strftime("%Y%m%d-%H%M%S")
    (DEPOT / A_TRIER).touch()               # d'abord : le ménage ne doit jamais passer avant la mise de côté
    sauve, neuf = DEPOT / "journal.sauve", DEPOT / "journal.neuf"
    bon = sauve.exists() and journal_sain(sauve)
    if not bon:
        dossiers_a_reprendre()
    if bon:
        shutil.copyfile(sauve, neuf)
    for n in ("journal.db-journal", "journal.db-wal", "journal.db-shm", "journal.db", *(() if bon else ("journal.sauve",))):
        if (DEPOT / n).exists():
            os.utime(DEPOT / n)             # compte les 30 jours à partir d'aujourd'hui
            deplacer(DEPOT / n, DEPOT / f"{n}.abime-{t}")
    if bon:
        deplacer(neuf, DEPOT / "journal.db")
        dit("⚠ Le journal était abîmé ou effacé. Rembobine repart de sa sauvegarde : la dernière heure peut manquer.")
    else:
        dit("⚠ Le journal était abîmé ou effacé, et il n'y avait pas de sauvegarde utilisable. Rembobine repart à neuf.")


def ouvrir_suivi():
    """Ouvre le journal et dit lequel. S'il est remplacé pendant ce temps, on recommence : sinon on écrirait dans l'ancien, pour rien."""
    while True:
        avant, db = quel_journal(), ouvrir()
        if avant == quel_journal():
            return db, avant
        db.close()


def rouvrir(db):
    """Après une erreur de journal abîmé : répare, et rend une connexion neuve."""
    try:
        if db:
            db.close()
    except sqlite3.Error:
        pass
    reparer()
    return ouvrir()


def sauver_journal(db):
    tmp = DEPOT / f"journal.sauve-{os.getpid()}"
    photo = sqlite3.connect(tmp)
    try:
        db.backup(photo)                    # recopie aussi les dégâts, s'il y en a : vérifié avant de remplacer la bonne
        bon = photo.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        photo.close()
    if not bon:                             # une page abîmée que personne n'avait encore relue
        tmp.unlink()
        raise sqlite3.DatabaseError("database disk image is malformed")
    os.replace(tmp, DEPOT / "journal.sauve")


def ouvrir():
    (DEPOT / "objets").mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DEPOT, 0o700)
    except OSError:
        pass
    if not (DEPOT / "journal.db").exists() and any((DEPOT / "objets").glob("*/*")):
        reparer()                           # effacé par erreur : sans ça, le ménage viderait les copies
    try:
        return preparer(ouvrir_journal())
    except sqlite3.DatabaseError as e:
        if not est_abime(e):
            raise
    reparer()
    return preparer(ouvrir_journal())


def preparer(db):
    """Met à niveau un journal qu'on vient d'ouvrir. En cas d'échec, il est refermé : ouvert, Windows ne pourrait pas le remplacer."""
    try:
        return mettre_a_niveau(db)
    except BaseException:
        db.close()
        raise


def mettre_a_niveau(db):
    db.execute("PRAGMA secure_delete=ON")
    for table, col in (("dossiers", "dev"), ("changements", "deplace")):
        if col not in {c[1] for c in db.execute(f"PRAGMA table_info({table})")}:
            try:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
            except sqlite3.OperationalError:
                pass                        # une autre fenêtre vient de l'ajouter
    db.execute("INSERT OR IGNORE INTO reglages VALUES('id',?)", (secrets.token_hex(6),))
    choisir_langue(db)
    if (DEPOT / A_TRIER).exists():
        mettre_de_cote(db)
    if (DEPOT / A_REPRENDRE).exists():
        reprendre_dossiers(db)
    return db


def reglage(db, cle, defaut=""):
    l = db.execute("SELECT valeur FROM reglages WHERE cle=?", (cle,)).fetchone()
    return l[0] if l else defaut


def regler(db, cle, valeur):
    db.execute("REPLACE INTO reglages VALUES(?,?)", (cle, str(valeur)))


