# ---------------------------------------------------------------- la fenêtre

CLE = os.environ.pop("REMBOBINE_CLE", "") or secrets.token_urlsafe(24)
VERROU = threading.Lock()       # une seule action à la fois
STATUT = {}                     # dossier -> message de la surveillance


def en_pause(db):
    return {l[0] for l in db.execute("SELECT dossier FROM pauses")}


def veiller_double(arret):
    while not arret.is_set():
        try:
            db = ouvrir()                   # rouvert à chaque fois : le journal a pu être réparé
            try:
                synchroniser(db)
            finally:
                db.close()
            STATUT["double"] = ""
        except Exception as e:
            STATUT["double"] = str(e)
        arret.wait(30)


def espace():
    """Place prise par les copies, recalculée au plus toutes les 30 s."""
    if time.time() - ESPACE.get("t", 0) > 30:
        ESPACE.update(t=time.time(), pris=sum(p.stat().st_size for p in (DEPOT / "objets").glob("*/*") if p.exists()))
    return {"pris": round(ESPACE["pris"] / 1e6, 1), "libre": shutil.disk_usage(DEPOT).free // 1_000_000_000}


ESPACE = {}


def veiller(arret):
    db = None                               # ouvert dans la boucle : un échec au démarrage ne doit pas arrêter la surveillance
    vus, bilan_fait, journal, abime = set(), 0, None, False
    while not arret.is_set():
        debut = time.time()
        if abime and db:                    # tout de suite : une autre partie du programme attend peut-être pour le réparer
            db.close()
            db = None
        if db is None or abime or quel_journal() != journal:
            try:
                with VERROU:
                    if abime:
                        rouvrir(db).close()
                        db, journal = ouvrir_suivi()
                        prevenir(tr("Le journal de Rembobine était abîmé. Il est réparé, et la surveillance continue."))
                    else:                   # premier tour, ou remplacé ou effacé par un autre programme
                        if db:
                            db.close()
                        db, journal = ouvrir_suivi()
                abime, vus = False, set()
            except Exception as e:
                STATUT["entretien"], abime = str(e), abime or est_abime(e)
                arret.wait(1 if abime else 5)
                continue
        try:
            pauses, dossiers = en_pause(db), db.execute("SELECT * FROM dossiers").fetchall()
        except sqlite3.DatabaseError as e:
            STATUT["entretien"], abime = str(e), est_abime(e)
            arret.wait(1)
            continue
        for d in dossiers:
            if d["id"] in pauses:
                vus.discard(d["id"])
                continue
            try:
                with VERROU:
                    trouves, ill = examiner(db, d, complet=d["id"] not in vus)
                    alerter(db, d, trouves)
                vus.add(d["id"])
                STATUT[d["id"]] = ("Dossier supprimé ! Ses fichiers sont récupérables." if not Path(d["chemin"]).exists()
                                   else "Accès refusé par l'ordinateur" if "." in ill else
                                   f"Disque presque plein : {len(SANS_PLACE[d['id']])} fichiers ne sont pas copiés. Libère de la place." if SANS_PLACE.get(d["id"]) else
                                   f"{len(ill)} fichier(s) sans copie à jour (illisibles ou ouverts)" if ill else "")
            except Exception as e:
                vus.discard(d["id"])
                STATUT[d["id"]] = str(e)
                abime = abime or est_abime(e)
        try:
            with VERROU:
                entretien(db)
                if time.time() - bilan_fait > 20:
                    bilan_fait = time.time()
                    noter_bilan(db)
        except Exception as e:
            STATUT["entretien"] = str(e)
            abime = abime or est_abime(e)
        arret.wait(repos(debut))


