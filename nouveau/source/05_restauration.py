# ---------------------------------------------------------------- restauration

def restaurer(db, dossier, plan, nom, illisibles):
    """plan = {chemin: (hash voulu ou None, mode)}. La restauration est elle-même annulable."""
    racine = Path(dossier["chemin"])
    racine.mkdir(parents=True, exist_ok=True)
    vraie = racine.resolve()
    sid = nouvelle_session(db, dossier, "retour", nom)
    ok, rates = 0, []
    # d'abord ce qu'il faut enlever, ensuite ce qu'il faut remettre
    for r, (h, mode) in sorted(plan.items(), key=lambda x: x[1][0] is not None):
        cible = racine / r
        tmp = None
        db.execute("UPDATE sessions SET vu=? WHERE id=?", (time.time(), sid))
        try:
            if r in SANS_PLACE.get(dossier["id"], ()):
                raise Erreur("sa version actuelle n'a pas pu être copiée, le disque est presque plein : laissé tel quel")
            if sous(r, illisibles):
                raise Erreur("fichier illisible ou en cours d'utilisation, laissé tel quel")
            if h is None:
                if vraie not in (cible.parent.resolve() / "x").parents:
                    raise Erreur("mène hors du dossier surveillé, laissé tel quel")
                if cible.exists():
                    if os.name == "nt":
                        os.chmod(cible, stat.S_IWRITE)
                    cible.unlink()
                p = cible.parent
                while p != racine and p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
                    p = p.parent
            else:
                o = copie_saine(db, h)
                # vérifié avant de créer quoi que ce soit : un lien peut mener ailleurs
                if vraie not in (cible.parent.resolve() / "x").parents:
                    raise Erreur("mène hors du dossier surveillé, laissé tel quel")
                cible.parent.mkdir(parents=True, exist_ok=True)
                if cible.is_dir() and not cible.is_symlink():
                    cible.rmdir()           # échoue s'il n'est pas vide, et c'est voulu
                fd, tmp = tempfile.mkstemp(dir=cible.parent, prefix=TMP)
                os.close(fd)
                shutil.copyfile(o, tmp)
                with open(tmp, "rb+") as x:
                    os.fsync(x.fileno())
                if os.name == "nt" and cible.exists():
                    os.chmod(cible, stat.S_IWRITE)
                os.replace(tmp, cible)
                date = db.execute("SELECT mtime FROM dates WHERE dossier=? AND hash=? ORDER BY chemin<>?",
                                  (dossier["id"], h, r)).fetchone()
                if date:
                    os.utime(cible, ns=(time.time_ns(), date[0]))
                if mode is not None:
                    os.chmod(cible, mode)
            ok += 1
        except (OSError, Erreur) as e:
            rates.append((r, str(e)))
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
    examiner(db, dossier, session=sid)
    db.execute("UPDATE sessions SET fin=? WHERE id=?", (time.time(), sid))
    dit(f"{ok} fichier(s) remis en état. (session {sid}, annulable elle aussi)")
    for r, m in rates:
        dit(f"  ⚠ {r} : {m}")
    if SANS_PLACE.get(dossier["id"]):
        avertir_illisibles(SANS_PLACE[dossier["id"]])
    return 1 if rates else 0


def confirmer(plan, etat, oui):
    for r, (h, _) in sorted(plan.items())[:30]:
        dit(f"  {'enlever ' if h is None else 'remettre' if r not in etat else 'rétablir'}  {r}")
    if len(plan) > 30:
        dit(f"  ... et {len(plan) - 30} autres")
    if oui:
        return True
    try:
        return oui("Continuer ? (o/n) ")
    except EOFError:
        return False


def etat_actuel(db, dossier):
    return {l["chemin"]: l["hash"] for l in db.execute(
        "SELECT chemin,hash FROM etat WHERE dossier=?", (dossier["id"],))}


def avertir_illisibles(ill):
    pleins = ill & set().union(*SANS_PLACE.values())
    if pleins:
        dit(f"⚠ Disque presque plein : {len(pleins)} fichiers ne sont pas copiés. Libère de la place.")
        for r in sorted(pleins)[:10]:
            dit(f"  ⚠ pas copié : {r}")
    for r in sorted(ill - pleins)[:10]:
        dit(f"  ⚠ pas de copie à jour (illisible ou en cours d'écriture) : {r}")


