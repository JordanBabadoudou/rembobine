#!/usr/bin/env python3
"""Rembobine : laisse une IA travailler sur tes fichiers, et reviens en arrière si besoin.

Fonctionne avec Python 3.9 ou plus, sans rien installer d'autre.

  python rembobine.py                              ouvre la fenêtre et surveille (tout-en-un)

Les mêmes choses en commandes, pour un serveur ou en cas de problème :

  python rembobine.py surveiller DOSSIER...        surveille en continu (Ctrl+C pour arrêter)
  python rembobine.py supprimes [DOSSIER]          liste les fichiers supprimés (--chercher MOT)
  python rembobine.py recuperer DOSSIER FICHIER    récupère un fichier ou un sous-dossier supprimé
  python rembobine.py lancer DOSSIER -- COMMANDE   lance une IA et note tout ce qu'elle change
  python rembobine.py liste                        montre les sessions
  python rembobine.py voir SESSION                 explique ce qui a changé
  python rembobine.py annuler SESSION              annule une session (ou --fichier NOM)
  python rembobine.py versions DOSSIER FICHIER     toutes les versions d'un fichier (--remettre NUMERO)
  python rembobine.py avant DOSSIER 14:31          remet tout le dossier comme à cette heure
  python rembobine.py double DISQUE                garde un double des copies sur un autre disque
  python rembobine.py reprendre DISQUE             ramène l'historique depuis ce double
  python rembobine.py demarrage oui                surveille dès l'ouverture de session
  python rembobine.py application                  fabrique l'application Mac
  python rembobine.py direct [DOSSIER]             montre les changements au moment où ils arrivent
  python rembobine.py repetition DOSSIER oui       l'IA travaille sur une copie, tu acceptes ensuite (accepter N, refuser N)
  python rembobine.py intouchable CHEMIN           interdit aux IA de changer ce dossier (--retirer pour lever)
  python rembobine.py langue auto|fr|en            change la langue (les commandes ont aussi un nom anglais : watch, undo...)
  python rembobine.py brancher claude-code         l'IA doit faire vérifier son travail avant de dire « c'est fait »
  python rembobine.py brancher                     la même chose pour une autre IA (MCP)
  python rembobine.py controles [TACHE]            montre les vérifications
  python rembobine.py nettoyer --jours 30          efface le vieil historique
  python rembobine.py retrouver                    après un journal abîmé : liste les copies qu'il ne connaît plus (--vers DOSSIER pour les reprendre)
  python rembobine.py oublier DOSSIER FICHIER      efface pour toujours l'historique d'un fichier
  python rembobine.py service DOSSIER...           prépare le démarrage automatique (serveur Linux)

Les copies sont rangées dans ~/.rembobine (ou dans le dossier donné par REMBOBINE_DEPOT).
"""
import argparse
import fnmatch
import functools
import difflib
import hashlib
import hmac
import importlib.util
import io
import json
import base64
import os
import plistlib
import re
import secrets
import shlex
import shutil
import signal
import socketserver
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import parse_qs, urlsplit

MAISON = Path.home() / ".rembobine"
if not MAISON.exists() and (Path.home() / ".retour").exists():
    MAISON = Path.home() / ".retour"        # historique des premiers essais
DEPOT = Path(os.environ.get("REMBOBINE_DEPOT") or MAISON).resolve()
TMP = ".rembobine-tmp-"
INTERVALLE = 1.0        # secondes entre deux vérifications
SESSION_VIVANTE = 15    # une session IA sans signe de vie depuis 15 s est considérée finie
RAFALE = 10             # changements à moins de 10 s d'écart : même ligne d'historique
PAUSE_LIBRE = 300       # sauf si on continue de modifier les mêmes fichiers (5 min)
RESERVE = 500_000_000   # espace disque à toujours laisser libre
PORT = 8765
VERSION = 28
APPLI = 19                      # change seulement quand l'application Mac doit être refaite
DEPOT_PUBLIC = "JordanBabadoudou/rembobine"   # « compte/projet » sur GitHub ; vide : pas de recherche de mise à jour
DE_COTE = 30 * 86400      # après un journal abîmé, les copies qu'il ne connaît plus sont gardées ce temps-là
JOURS = 90               # durée de l'historique par défaut
LOURD = 5_000_000        # au-delà, on ne garde pas toutes les versions intermédiaires
IGNORES = (".DS_Store", ".localized", "Thumbs.db", "desktop.ini", "~$*", ".~lock.*#", "*.swp", "*.swo",
           "*.crdownload", "*.part", "node_modules", "__pycache__", ".Spotlight-V100", ".Trashes", ".fseventsd",
           ".rembobine-tmp-*", ".retour-tmp-*", "Rembobine-repetition.nosync")
REPET = "Rembobine-repetition.nosync"
ALERTE = 20             # suppressions d'un coup qui déclenchent une alerte

SCHEMA = """
CREATE TABLE IF NOT EXISTS dossiers(id INTEGER PRIMARY KEY, chemin TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, dossier INT, genre TEXT, nom TEXT,
  debut REAL, vu REAL, fin REAL);
CREATE TABLE IF NOT EXISTS etat(dossier INT, chemin TEXT, hash TEXT, taille INT, mtime INT,
  ctime INT, mode INT, PRIMARY KEY(dossier, chemin));
CREATE TABLE IF NOT EXISTS changements(id INTEGER PRIMARY KEY, dossier INT, session INT, quand REAL,
  chemin TEXT, avant TEXT, apres TEXT, mode_avant INT);
CREATE TABLE IF NOT EXISTS meta(cle TEXT PRIMARY KEY, value REAL);
CREATE TABLE IF NOT EXISTS reglages(cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS taches(id INTEGER PRIMARY KEY, dossier INT, session INT, demande TEXT, vraie TEXT,
  permis TEXT, depart INT, debut REAL, verifie REAL, jusqua INT, statut TEXT, rapport TEXT);
CREATE TABLE IF NOT EXISTS demandes(id INTEGER PRIMARY KEY, dossier INT, client TEXT, texte TEXT, depart INT, quand REAL);
CREATE TABLE IF NOT EXISTS dates(dossier INT, chemin TEXT, hash TEXT, mtime INT, PRIMARY KEY(dossier,chemin,hash)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS a_effacer(hash TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sans_copie(dossier INT, chemin TEXT, PRIMARY KEY(dossier,chemin));
CREATE TABLE IF NOT EXISTS de_cote(hash TEXT PRIMARY KEY, jusqua REAL);
CREATE TABLE IF NOT EXISTS repetitions(id INTEGER PRIMARY KEY, dossier INT, tache INT, copie TEXT, debut REAL, statut TEXT, base TEXT, resultat TEXT);
CREATE TABLE IF NOT EXISTS rep_fichiers(repetition INT, chemin TEXT, avant TEXT, apres TEXT, mode INT, vient TEXT, PRIMARY KEY(repetition,chemin));
CREATE TABLE IF NOT EXISTS interdits(dossier INT, chemin TEXT, PRIMARY KEY(dossier,chemin));
CREATE TABLE IF NOT EXISTS pauses(dossier INTEGER PRIMARY KEY);
CREATE INDEX IF NOT EXISTS i1 ON changements(dossier, chemin, id);
CREATE INDEX IF NOT EXISTS i2 ON changements(session);
"""


class Erreur(Exception):
    pass


class DisquePlein(Erreur):
    """Plus de place pour copier ce fichier. Les autres peuvent continuer."""


def repos(debut):
    """Attend plus longtemps si l'examen est lourd, pour ne pas occuper l'ordinateur."""
    return max(INTERVALLE, 5 * (time.time() - debut))


def heure(t, fmt="%Y-%m-%d %H:%M:%S"):
    return datetime.fromtimestamp(t).strftime(fmt)


def dit(*a):
    print(tr(" ".join(map(str, a))), flush=True)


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


# ---------------------------------------------------------------- langue
#
# Le programme parle français à l'intérieur ; tr() traduit au moment d'afficher. Un historique écrit
# en français s'affiche donc en anglais dès qu'on change de langue. {x} = texte gardé tel quel,
# {x~} = texte à traduire aussi, {k} = un nombre.

LANGUE = os.environ.get("REMBOBINE_LANGUE", "fr")
LANGUES = ("auto", "fr", "en")
TEXTES = {
    "Pas de copie numéro {n}. Regarde avec : retrouver": "No copy number {n}. Look with: salvage",
    "Aucune copie mise de côté. C'est normal : il n'y en a qu'après un journal abîmé ou effacé.": "No copy set aside. That's normal: there are some only after a damaged or deleted journal.",
    "Copies mises dans {d} : {n}. Rien n'a été remplacé.": "Copies put in {d}: {n}. Nothing was replaced.",
    "Copies que le journal ne connaît plus : {n}": "Copies the journal no longer knows: {n}",
    "Gardées jusqu'au {d}. Pour les reprendre : retrouver --vers DOSSIER (ou --numero N)": "Kept until {d}. To take them back: salvage --to FOLDER (or --number N)",
    "Choisis un dossier à toi, pas celui de Rembobine.": "Choose a folder of yours, not Rembobine's.",
    "sans nom": "no name",
    "Copies retrouvées": "Recovered copies",
    "mène hors du dossier choisi": "leads outside the chosen folder",
    "Une autre réparation du journal est en cours. Réessaie dans un instant.": "The journal is already being repaired. Try again in a moment.",
    "Le journal est abîmé, mais un autre programme l'utilise encore. Ferme les autres fenêtres de Rembobine et réessaie.": "The journal is damaged, but another program is still using it. Close the other Rembobine windows and try again.",
    "⚠ Le journal était abîmé ou effacé, et il n'y avait pas de sauvegarde utilisable. Rembobine repart à neuf.": "⚠ The journal was damaged or deleted, and there was no usable backup. Rembobine starts afresh.",
    "⚠ {n} fichiers n'ont pas de copie à jour. Si l'IA les change, leur contenu actuel sera perdu :": "⚠ {n} files have no up-to-date copy. If the AI changes them, their current content will be lost:",
    "Lancer quand même ? (o/n)": "Run anyway? (y/n)",
    "L'IA n'a pas été lancée. Libère de la place ou ferme ces fichiers, ou ajoute --sans-copie si tu acceptes de les risquer.": "The AI was not started. Free some space or close these files, or add --without-copy if you accept the risk.",
    "⚠ Le disque se remplit : ce que fait l'IA n'est plus copié. Elle est arrêtée.": "⚠ The disk is filling up: what the AI does is no longer copied. It has been stopped.",
    "Session {s} terminée. Bilan incomplet : {n} fichiers ont pu changer sans copie.": "Session {s} finished. Incomplete summary: {n} files may have changed without a copy.",
    "{n} fichiers n'ont pas de copie à jour : {l}. Si tu les changes, leur contenu actuel sera perdu. Ne change rien et dis-le à l'utilisateur : il doit libérer de la place ou fermer ces fichiers.": "{n} files have no up-to-date copy: {l}. If you change them, their current content will be lost. Don't change anything and tell the user: they need to free some space or close these files.",
    "Le journal de Rembobine était abîmé. Il vient d'être réparé : recommence avec commencer.": "Rembobine's journal was damaged. It has just been repaired: start again with commencer.",
    "« {f} » n'a pas de copie à jour, parce que le disque est presque plein. Si tu le changes, son contenu actuel sera perdu. Ne le change pas, et dis à l'utilisateur de libérer de la place.": "“{f}” has no up-to-date copy because the disk is almost full. If you change it, its current content will be lost. Don't change it, and tell the user to free some space.",
    "Le journal de Rembobine était abîmé. Il est réparé, et la surveillance continue.": "Rembobine's journal was damaged. It is repaired, and watching continues.",
    "Le journal était abîmé. Il vient d'être réparé : réessaie.": "The journal was damaged. It has just been repaired: try again.",
    "Le journal était abîmé. Il vient d'être réparé : relance ta commande.": "The journal was damaged. It has just been repaired: run your command again.",
    "⚠ Le journal était abîmé ou effacé. Rembobine repart de sa sauvegarde : la dernière heure peut manquer.": "⚠ The journal was damaged or deleted. Rembobine restarts from its backup: the last hour may be missing.",
    "{n} copies que le journal ne connaît plus sont gardées 30 jours.": "{n} copies the journal no longer knows are kept for 30 days.",
    "sa version actuelle n'a pas pu être copiée, le disque est presque plein : laissé tel quel": "its current version couldn't be copied, the disk is almost full: left as is",
    "⚠ Disque presque plein : {n} fichiers ne sont pas copiés. Libère de la place.": "⚠ Disk almost full: {n} files aren't copied. Free some space.",
    "Disque presque plein : {n} fichiers ne sont pas copiés. Libère de la place.": "Disk almost full: {n} files aren't copied. Free some space.",
    "⚠ pas copié : {f}": "⚠ not copied: {f}",
    "Une version plus récente est déjà installée.": "A newer version is already installed.",
    "Rembobine tourne déjà. Je rouvre sa page.": "Rembobine is already running. Opening its page.",
    "Je mets Rembobine à jour...": "Updating Rembobine...",
    "C'est fait. Tu peux fermer cette fenêtre.": "Done. You can close this window.",
    "GitHub ne répond pas : {e}": "GitHub isn't answering: {e}",
    "Le fichier reçu est trop gros. Je n'ai rien changé.": "The downloaded file is too big. Nothing was changed.",
    "GitHub a répondu quelque chose d'inattendu. Je n'ai rien changé.": "GitHub sent an unexpected answer. Nothing was changed.",
    "Rembobine n'est pas encore publié : il n'y a pas d'endroit où chercher.": "Rembobine isn't published yet: there is nowhere to look.",
    "Tu as déjà la dernière version ({v}).": "You already have the latest version ({v}).",
    "Le fichier reçu n'est pas celui annoncé. Je n'ai rien changé.": "The downloaded file isn't the announced one. Nothing was changed.",
    "Le fichier reçu est abîmé. Je n'ai rien changé.": "The downloaded file is damaged. Nothing was changed.",
    "Version {v} installée. Rembobine redémarre.": "Version {v} installed. Rembobine is restarting.",
    "Résumé chaque jour à {h} h.": "Summary every day at {h}:00.",
    "Résumé du soir arrêté.": "Evening summary turned off.",
    "Ouvrir Rembobine": "Open Rembobine",
    "Quitter (arrête la surveillance)": "Quit (stops watching)",
    "{n} fichiers viennent de disparaître de {d}.": "{n} files just disappeared from {d}.",
    "Si ce n'était pas voulu, tu peux les récupérer maintenant.": "If you didn't mean it, you can recover them now.",
    "Plus tard": "Later",
    "Voir": "View",
    "Récupérer": "Recover",
    "C'est noté. Ils restent récupérables dans Fichiers supprimés.": "Noted. You can still recover them in Deleted files.",
    "Rien à récupérer.": "Nothing to recover.",
    "- {i} : modifié, intouchable. {d}": "- {i}: changed, off limits. {d}",
    "Pas permis :": "Not permitted:",
    "Impossible de préparer la copie de travail : {e}": "The working copy couldn't be made: {e}",
    "Pas assez de place pour une copie de travail.": "Not enough space for a working copy.",
    "La copie de travail n'est plus là.": "The working copy is gone.",
    "REFUSÉ. L'utilisateur n'a rien gardé de la tâche {t}. Ses fichiers n'ont pas changé.": "REJECTED. The user kept nothing from task {t}. Their files didn't change.",
    "ACCEPTÉ. L'utilisateur a décidé pour la tâche {t} :": "ACCEPTED. The user decided on task {t}:",
    "- {x} : gardé": "- {x}: kept",
    "- {x} : en partie": "- {x}: in part",
    "- {x} : refusé": "- {x}: rejected",
    "RIEN N'A CHANGÉ dans la copie de la tâche {t}. Travaille dans : {c}": "NOTHING CHANGED in the copy for task {t}. Work in: {c}",
    "Tu peux appeler corriger pour enlever de la copie ce qui n'est pas permis.": "You can call corriger to remove from the copy what isn't permitted.",
    "Tout ce qui a changé était permis.": "Everything that changed was permitted.",
    "RÉPÉTITION PRÊTE. Tâche {t} : les vrais fichiers n'ont PAS changé.": "REHEARSAL READY. Task {t}: the real files have NOT changed.",
    "Dis à l'utilisateur d'ouvrir Rembobine, onglet Contrôle des IA, pour accepter ou refuser. Ne dis pas que c'est fait.": "Tell the user to open Rembobine, AI checks tab, to accept or reject. Don't say it's done.",
    "L'utilisateur a déjà décidé pour cette répétition.": "The user has already decided on this rehearsal.",
    "Cette répétition n'attend plus de réponse.": "This rehearsal is no longer waiting for an answer.",
    "intouchable pour les IA": "off limits to AIs",
    "tu as changé ce fichier pendant la répétition": "you changed this file during the rehearsal",
    "ce fichier n'a pas pu être écrit": "this file couldn't be written",
    "Les IA travailleront sur une copie. Rien ne changera sans ton accord.": "AIs will work on a copy. Nothing will change without your approval.",
    "Les IA travaillent de nouveau directement dans ce dossier.": "AIs work directly in this folder again.",
    "Tout est refusé. Tes fichiers n'ont pas bougé.": "Everything is rejected. Your files didn't move.",
    "{n} fichier(s) mis à jour. Tu peux encore annuler dans l'historique.": "{n} file(s) updated. You can still undo it in the history.",
    "(répétition)": "(rehearsal)",
    "pas dans la demande": "not in the request",
    "Pour décider : accepter NUMERO, ou refuser NUMERO": "To decide: accept NUMBER, or reject NUMBER",
    "Accepter tout, même ce qui n'était pas dans la demande ? (o/n)": "Accept everything, even what wasn't in the request? (y/n)",
    "Accepter ce qui était dans la demande ? (o/n)": "Accept what was in the request? (y/n)",
    "Tâche {t} commencée, en répétition.": "Task {t} started, as a rehearsal.",
    "Travaille SEULEMENT dans cette copie : {c}": "Work ONLY in this copy: {c}",
    "Puis appelle verifier avec tache={t}. Les vrais fichiers ne changeront que si l'utilisateur accepte.": "Then call verifier with tache={t}. The real files will only change if the user accepts.",
    "Une IA attend ton accord dans {d}. Ouvre Rembobine pour voir ses changements.": "An AI is waiting for your approval in {d}. Open Rembobine to see its changes.",
    "Vrai si l'utilisateur veut voir avant que ses fichiers changent : tu travailles alors sur une copie.": "True if the user wants to look before their files change: you then work on a copy.",
    "à accepter": "to accept",
    "accepté": "accepted",
    "refusé": "rejected",
    "« {d} » est en répétition : ne change pas les vrais fichiers. Travaille seulement dans la copie : {c}": "“{d}” is in rehearsal: don't change the real files. Work only in the copy: {c}",
    "« {d} » est en répétition : ne change pas les vrais fichiers. Appelle d'abord commencer (outil Rembobine), puis travaille dans la copie qu'il te donne.": "“{d}” is in rehearsal: don't change the real files. Call commencer first (Rembobine tool), then work in the copy it gives you.",
    "Ta copie de travail a changé sans vérification. Appelle verifier avec tache={t} (outil Rembobine) avant de répondre.": "Your working copy changed without a check. Call verifier with tache={t} (Rembobine tool) before you answer.",
    "travail accepté": "accepted work",
    "« {p} » est intouchable : l'utilisateur interdit aux IA de le changer. Dis-le-lui, et demande-lui de lever l'interdiction s'il le veut.": "“{p}” is off limits: the user forbids AIs to change it. Tell them, and ask them to lift the restriction if they want to.",
    "« {p} » est intouchable : l'utilisateur interdit aux IA de le changer. N'essaie pas autrement, dis-le-lui.": "“{p}” is off limits: the user forbids AIs to change it. Don't try another way, tell them.",
    "Intouchable, même si on te le demande : {l}": "Off limits, even if you are asked: {l}",
    "créé, intouchable": "created, off limits",
    "modifié, intouchable": "changed, off limits",
    "supprimé, intouchable": "deleted, off limits",
    "{f} est écrit d'une façon que je ne sais pas modifier. Utilise « Copier le réglage ».": "{f} is written in a way I can't change. Use “Copy the settings”.",
    "Codex est débranché. Quitte-le complètement, puis rouvre-le.": "Codex is disconnected. Quit it completely, then open it again.",
    "Codex est branché. Rouvre-le, tape /hooks et accepte les déclencheurs de Rembobine : sans ça, il ne peut pas être arrêté.": "Codex is connected. Open it again, type /hooks and accept Rembobine's hooks: without that, it can't be stopped.",
    "Ajouter l'outil Rembobine dans {f}, avec trois déclencheurs :": "Add the Rembobine tool to {f}, with three triggers:",
    "- l'IA est arrêtée si elle vise un dossier intouchable ;": "- the AI is stopped if it targets a folder that is off limits;",
    "- elle doit faire vérifier ses changements avant de terminer.": "- it must have its changes checked before it finishes.",
    "Plus simple : brancher claude-code, brancher claude ou brancher cursor, brancher codex": "Simpler: connect claude-code, connect claude or connect cursor, connect codex",
    "Cet endroit n'est pas dans un dossier surveillé. Fais-le surveiller d'abord.": "This place isn't in a watched folder. Have it watched first.",
    "Les IA peuvent de nouveau changer « {r} ».": "AIs can change “{r}” again.",
    "Aucune IA n'a plus le droit de changer « {r} ».": "No AI is allowed to change “{r}” any more.",
    "Une IA vient de changer un endroit intouchable dans {d}. Ouvre Rembobine pour le remettre.": "An AI just changed something off limits in {d}. Open Rembobine to put it back.",
    "INTOUCHABLE": "OFF LIMITS",
    "Disque plein ou presque : les nouveaux changements ne sont plus copiés. Libère de la place, ou lance : rembobine.py nettoyer --jours 7": "The disk is full or almost full: new changes are no longer copied. Free up some space, or run: rembobine.py clean --days 7",
    "Ce dossier n'est pas surveillé : {p}": "This folder isn't being watched: {p}",
    "Ce dossier n'est pas surveillé : {p} Demande à l'utilisateur de l'ajouter lui-même dans Rembobine.": "This folder isn't being watched: {p} Ask the user to add it themselves in Rembobine.",
    "Dossier introuvable : {p}": "Folder not found: {p}",
    "Impossible : les copies de sécurité ({d}) seraient dans le dossier surveillé.\nChoisis un dossier plus précis, par exemple Documents.": "Not possible: the safety copies ({d}) would be inside the watched folder.\nChoose a narrower folder, such as Documents.",
    "Ce dossier chevauche un dossier déjà surveillé : {q}": "This folder overlaps one that is already watched: {q}",
    "changements hors session IA": "changes outside an AI session",
    "Le dossier n'est plus là : {r} (disque débranché ?)": "The folder is gone: {r} (disk unplugged?)",
    "copie de départ ({n} fichiers)": "first copy ({n} files)",
    "copie de départ": "first copy",
    "créé": "created",
    "modifié": "changed",
    "supprimé": "deleted",
    "déplacé": "moved",
    "... et {n} autres": "... and {n} more",
    "⚠ {n} fichiers supprimés d'un coup. Pour annuler : liste, puis annuler SESSION": "⚠ {n} files deleted at once. To undo: list, then undo SESSION",
    "fichier illisible ou en cours d'utilisation, laissé tel quel": "file unreadable or in use, left as it is",
    "mène hors du dossier surveillé, laissé tel quel": "leads outside the watched folder, left as it is",
    "{n} fichier(s) remis en état. (session {s}, annulable elle aussi)": "{n} file(s) restored. (session {s}, which can be undone too)",
    "⚠ {r} : {m~}": "⚠ {r}: {m}",
    "enlever   {r}": "remove    {r}",
    "remettre  {r}": "bring back  {r}",
    "rétablir  {r}": "restore   {r}",
    "Continuer ? (o/n)": "Continue? (y/n)",
    "⚠ pas de copie à jour (illisible ou en cours d'écriture) : {r}": "⚠ no up-to-date copy (unreadable or being written): {r}",
    "aucune valeur changée (mise en forme ou autre)": "no value changed (formatting or something else)",
    "contenu changé (pas de détail pour ce type de fichier)": "content changed (no detail for this type of file)",
    "aucun texte changé (mise en forme ou autre)": "no text changed (formatting or something else)",
    "contenu changé (impossible de lire le détail)": "content changed (the detail can't be read)",
    "... et {n} autres différences": "... and {n} more differences",
    "Aucun dossier choisi. Exemple : surveiller Documents": "No folder chosen. Example: watch Documents",
    "⚠ {e~} J'attends son retour.": "⚠ {e} Waiting for it to come back.",
    "Surveillance de {d} (Ctrl+C pour arrêter)": "Watching {d} (Ctrl+C to stop)",
    "Il manque la commande. Exemple : lancer Documents -- claude": "The command is missing. Example: run Documents -- claude",
    "Commande introuvable : {c}": "Command not found: {c}",
    "Copie de sécurité avant de commencer...": "Making a safety copy before starting...",
    "Session {s} commencée.": "Session {s} started.",
    "Session {s} terminée. {b~}": "Session {s} finished. {b}",
    "Détails : voir {s}     Tout annuler : annuler {t}": "Details: show {s}     Undo everything: undo {t}",
    "aucun changement": "no change",
    "départ": "start",
    "hors IA": "not AI",
    "retour": "rewind",
    "IA": "AI",
    "Aucun dossier surveillé pour l'instant.": "No folder is being watched yet.",
    "La session {s} n'existe pas. Regarde avec : liste": "Session {s} doesn't exist. Check with: list",
    "{r} : déplacé vers {d}": "{r}: moved to {d}",
    "{r} : créé puis supprimé": "{r}: created then deleted",
    "{r} : modifié puis remis pareil": "{r}: changed then put back",
    "{r} : créé": "{r}: created",
    "{r} : modifié": "{r}: changed",
    "{r} : supprimé": "{r}: deleted",
    "La copie de départ ne s'annule pas.": "The first copy can't be undone.",
    "Cette session est encore en cours. Arrête d'abord l'IA.": "This session is still running. Stop the AI first.",
    "« {f} » n'a pas été touché pendant cette session.": "“{f}” wasn't touched during this session.",
    "⚠ {r} a encore changé depuis cette session : laissé tel quel (--forcer pour l'écraser)": "⚠ {r} has changed again since this session: left as it is (--force to overwrite it)",
    "⚠ {r} a encore changé depuis cette session : laissé tel quel. Ouvre Détails pour choisir": "⚠ {r} has changed again since this session: left as it is. Open Details to choose",
    "Rien à annuler.": "Nothing to undo.",
    "Rien n'a été changé.": "Nothing was changed.",
    "annulation de la session {s}": "undo of session {s}",
    "Cette version n'existe pas, ou l'historique vient de changer. Regarde la liste à nouveau.": "This version doesn't exist, or the history just changed. Check the list again.",
    "Le fichier est déjà comme ça.": "The file is already like that.",
    "version de {h} remise : {f}": "version from {h} restored: {f}",
    "Aucune ancienne version de ce fichier. Donne son chemin dans le dossier, par exemple Factures/a.txt": "No older version of this file. Give its path inside the folder, for example Invoices/a.txt",
    "<- actuelle": "<- current",
    "Pour en remettre une : ajoute --remettre NUMERO": "To restore one: add --restore NUMBER",
    "Heure non comprise. Exemples : 14:31 ou 2026-12-24 14:31": "Time not understood. Examples: 14:31 or 2026-12-24 14:31",
    "Cette heure n'est pas encore passée. Pour hier, donne aussi la date.": "That time hasn't come yet. For yesterday, give the date too.",
    "L'historique de ce dossier commence le {h}.": "This folder's history starts on {h}.",
    "Le dossier est déjà comme à cette heure-là.": "The folder is already as it was at that time.",
    "Tout le dossier va revenir au {h}, y compris ton propre travail fait depuis :": "The whole folder will go back to {h}, including your own work since then:",
    "{d} va revenir au {h}, y compris ton propre travail fait depuis :": "{d} will go back to {h}, including your own work since then:",
    "retour au {h}": "back to {h}",
    "... et {n} autres (--nombre pour en voir plus)": "... and {n} more (--count to see more)",
    "aucun fichier supprimé": "no deleted file",
    "Aucun fichier supprimé ne correspond. Regarde avec : supprimes": "No deleted file matches. Check with: deleted",
    "récupération de {n} fichier(s) supprimé(s)": "{n} deleted file(s) recovered",
    "Cette commande est pour les serveurs Linux avec systemd.": "This command is for Linux servers with systemd.",
    "# dossier surveillé : {d}": "# watched folder: {d}",
    "# 1. Enregistre ce texte dans /etc/systemd/system/rembobine.service": "# 1. Save this text in /etc/systemd/system/rembobine.service",
    "# 3. Vérifie : systemctl status rembobine": "# 3. Check: systemctl status rembobine",
    "Description=Rembobine, surveillance des fichiers": "Description=Rembobine, file watcher",
    "la copie de sécurité est absente ou abîmée": "the safety copy is missing or damaged",
    "Le double doit être ailleurs que les copies principales.": "The second copy must be somewhere other than the main copies.",
    "Impossible : cet endroit est dans un dossier surveillé ({q}).": "Not possible: this place is inside a watched folder ({q}).",
    "Impossible d'écrire à cet endroit : {e}": "Can't write to this place: {e}",
    "Double absent (disque débranché ?)": "Second copy missing (disk unplugged?)",
    "Le disque du double est plein.": "The second copy's disk is full.",
    "Double à jour dans {d}": "Second copy up to date in {d}",
    "⚠ C'est le même disque que les copies principales : si ce disque meurt, tout est perdu.": "⚠ This is the same disk as the main copies: if it dies, everything is lost.",
    "Il y a déjà un historique ici. Rien n'a été changé.": "There is already a history here. Nothing was changed.",
    "Aucun double trouvé dans {p}": "No second copy found in {p}",
    "Reprise depuis {s}...": "Restoring from {s}...",
    "Historique repris. Regarde avec : liste, ou supprimes": "History restored. Check with: list, or deleted",
    "Le Mac a refusé le démarrage automatique : {e}": "The Mac refused automatic start: {e}",
    "Démarrage automatique activé.": "Automatic start is on.",
    "Démarrage automatique désactivé.": "Automatic start is off.",
    "Il faut garder au moins 1 jour.": "Keep at least 1 day.",
    "{n} copie(s) effacée(s), {o} Mo libérés.": "{n} copy(ies) deleted, {o} MB freed.",
    "Ce fichier existe encore. Supprime-le d'abord, sinon il serait recopié.": "This file still exists. Delete it first, or it would be copied again.",
    "Effacer pour toujours l'historique de « {f} » ? (o/n)": "Delete the history of “{f}” for good? (y/n)",
    "⚠ Pas encore effacé du double : {e~} Ce sera fait dès qu'il sera rebranché.": "⚠ Not deleted from the second copy yet: {e} It will be done as soon as it's plugged in again.",
    "Aucun historique pour ce fichier.": "No history for this file.",
    "Historique effacé.": "History deleted.",
    "mise en forme conditionnelle": "conditional formatting",
    "cellules fusionnées": "merged cells",
    "validation de données": "data validation",
    "tableau croisé": "pivot table",
    "objet incorporé": "embedded object",
    "graphique": "chart",
    "image": "picture",
    "macro": "macro",
    "dessin, forme ou graphique placé": "drawing, shape or placed chart",
    "formule remplacée par une valeur fixe": "formula replaced by a fixed value",
    "nombre changé en texte": "number turned into text",
    "perdu": "lost",
    "présent": "present",
    "(absent)": "(missing)",
    "(absente)": "(missing)",
    "(vide)": "(empty)",
    "(rien)": "(nothing)",
    "ce fichier ne se compare pas ligne par ligne": "this file can't be compared line by line",
    "ce fichier est trop long pour être comparé ligne par ligne": "this file is too long to compare line by line",
    "« {p} » n'est pas dans le dossier surveillé.": "“{p}” isn't in the watched folder.",
    "Permis non compris : « {p} »": "Permission not understood: “{p}”",
    "Cellules non comprises : « {z} ». Exemple : Budget!B2:B5": "Cells not understood: “{z}”. Example: Budget!B2:B5",
    "« {p} » ne peut pas être lu comme un classeur Excel.": "“{p}” can't be read as an Excel workbook.",
    "Précise la feuille : {f}. Exemple : {g}!B2": "Name the sheet: {f}. Example: {g}!B2",
    "Zone non comprise : « {z} ». Exemple : L3-L5": "Range not understood: “{z}”. Example: L3-L5",
    "La tâche {t} n'existe pas.": "Task {t} doesn't exist.",
    "modifié, détail illisible ({x~})": "changed, detail unreadable ({x})",
    "réenregistré, même contenu": "saved again, same content",
    "structure de feuille inconnue": "unknown sheet structure",
    "{r} contient une formule partagée avec d'autres cellules": "{r} holds a formula shared with other cells",
    "la feuille « {f} » n'existait pas avant": "the sheet “{f}” didn't exist before",
    "Pas dans la liste des dépassements : {l}": "Not in the list of unpermitted changes: {l}",
    "le résultat ne correspond pas à ce qui était prévu": "the result doesn't match what was expected",
    "{r} : correction précise impossible ({e~}). Rien n'a été touché dans ce fichier.": "{r}: precise fix not possible ({e}). Nothing was touched in this file.",
    "correction de la tâche {t}": "fix for task {t}",
    "VÉRIFIÉ. Tâche {t} : tout ce qui a changé était permis.": "VERIFIED. Task {t}: everything that changed was permitted.",
    "RIEN N'A CHANGÉ dans le dossier pour la tâche {t}. Ne dis pas que le travail est fait.": "NOTHING CHANGED in the folder for task {t}. Don't say the work is done.",
    "VÉRIFICATION INCOMPLÈTE : ces fichiers sont ouverts ou illisibles : {l}": "CHECK INCOMPLETE: these files are open or unreadable: {l}",
    "DÉPASSEMENT. Tâche {t} : {n} changement(s) non permis :": "NOT PERMITTED. Task {t}: {n} change(s) not permitted:",
    "Si c'est toi qui les as faits, appelle corriger. Si ce n'est pas toi, l'utilisateur travaille peut-être en même temps : n'y touche pas et dis-le-lui.": "If you made them, call corriger. If you didn't, the user may be working at the same time: leave them alone and tell the user.",
    "Permis et bien changé :": "Permitted and changed:",
    "{n} changement(s) d'autres tâches déjà vérifiées, laissés tels quels.": "{n} change(s) from other tasks already verified, left as they are.",
    "Ceci prouve CE QUI a changé, pas que les valeurs sont justes.": "This proves WHAT changed, not that the values are right.",
    "- {i} : modifié. {d}": "- {i}: changed. {d}",
    "- {i} : {a~} → {b~} ({n~})": "- {i}: {a} → {b} ({n})",
    "- {i} : {a~} → {b~}": "- {i}: {a} → {b}",
    "- {i} : {n~}": "- {i}: {n}",
    "Une ligne vide a bougé.": "An empty line moved.",
    "Ajouté : « {x} »": "Added: “{x}”",
    "Supprimé : « {x} »": "Deleted: “{x}”",
    "« {u} » devient « {v} ».": "“{u}” becomes “{v}”.",
    "« {u} » enlevé.": "“{u}” removed.",
    "« {v} » ajouté.": "“{v}” added.",
    "Un espace a changé.": "A space changed.",
    "Un paragraphe a été réécrit.": "A paragraph was rewritten.",
    "Une ligne a été réécrite.": "A line was rewritten.",
    "« {n} »": "“{n}”",
    "La case {r}": "Cell {r}",
    "La feuille « {f} » a été ajoutée.": "The sheet “{f}” was added.",
    "La feuille « {f} » a été supprimée ou renommée.": "The sheet “{f}” was deleted or renamed.",
    "La feuille « {f} » a été masquée ou affichée.": "The sheet “{f}” was hidden or shown.",
    "Perdu dans le fichier : {g~} ({x} avant, {y} maintenant).": "Lost from the file: {g} ({x} before, {y} now).",
    "Le nom de zone « {n} » a changé.": "The named range “{n}” changed.",
    "{n~} ne se calcule plus tout seul : la formule a été remplacée par {v}.": "{n} is no longer calculated automatically: the formula was replaced by {v}.",
    "{n~} : la formule a été effacée.": "{n}: the formula was deleted.",
    "{n~} se calcule maintenant tout seul ({u} avant).": "{n} is now calculated automatically ({u} before).",
    "{n~} se calcule maintenant tout seul.": "{n} is now calculated automatically.",
    "{n~} : la formule a changé.": "{n}: the formula changed.",
    "{n~} : le nombre {v} est devenu du texte, il ne comptera plus dans les totaux.": "{n}: the number {v} became text, so totals will no longer count it.",
    "{n~} : {v} ajouté.": "{n}: {v} added.",
    "{n~} : {u} effacé.": "{n}: {u} deleted.",
    "{n~} passe de {u} à {v}.": "{n} goes from {u} to {v}.",
    "{k} ligne ajoutée : « {x} »": "{k} row added: “{x}”",
    "{k} lignes ajoutées : « {x} »": "{k} rows added: “{x}”",
    "{k} ligne supprimée : « {x} »": "{k} row deleted: “{x}”",
    "{k} lignes supprimées : « {x} »": "{k} rows deleted: “{x}”",
    "1 ligne enlevée.": "1 line removed.",
    "{k} lignes enlevées.": "{k} lines removed.",
    "1 ligne ajoutée.": "1 line added.",
    "{k} lignes ajoutées.": "{k} lines added.",
    "1 paragraphe enlevé.": "1 paragraph removed.",
    "{k} paragraphes enlevés.": "{k} paragraphs removed.",
    "1 paragraphe ajouté.": "1 paragraph added.",
    "{k} paragraphes ajoutés.": "{k} paragraphs added.",
    "L'image a changé ({a} avant, {b} maintenant).": "The picture changed ({a} before, {b} now).",
    "Aucune valeur n'a changé. La mise en forme, peut-être.": "No value changed. The formatting, perhaps.",
    "Aucun mot n'a changé. La mise en forme, peut-être.": "No word changed. The formatting, perhaps.",
    "Aucun texte n'a changé.": "No text changed.",
    "Le contenu a changé ({a} avant, {b} maintenant). Rembobine ne sait pas montrer ce type de fichier.": "The content changed ({a} before, {b} now). Rembobine can't show this type of file.",
    "structure du document inconnue": "unknown document structure",
    "ce passage contient une note ou un commentaire": "this passage contains a note or a comment",
    "ce passage contient une image ou un lien qui n'est plus dans le document": "this passage contains a picture or a link that is no longer in the document",
    "les deux versions du document n'ont pas le même format": "the two versions of the document don't have the same format",
    "ce passage est dans une zone de texte qui a changé": "this passage is in a text box that changed",
    "ce passage contient un saut de section": "this passage contains a section break",
    "ce passage était dans un tableau": "this passage was in a table",
    "ce passage touche un tableau": "this passage touches a table",
    "ce passage est dans un tableau": "this passage is in a table",
    "La case {r} a encore changé depuis. Regarde l'onglet Versions.": "Cell {r} has changed again since then. See the Versions tab.",
    "Ce passage a encore changé depuis. Regarde l'onglet Versions.": "This passage has changed again since then. See the Versions tab.",
    "Ce changement ne s'annule pas seul. Annule le fichier au complet.": "This change can't be undone on its own. Undo the whole file.",
    "Le résultat ne correspond pas à ce qui était prévu. Rien n'a été touché.": "The result doesn't match what was expected. Nothing was touched.",
    "Ce changement n'existe pas.": "This change doesn't exist.",
    "Impossible d'annuler ce changement tout seul : {e~}. Rien n'a été touché.": "This change can't be undone on its own: {e}. Nothing was touched.",
    "Ce fichier n'a pas d'avant et d'après à comparer.": "This file has no before and after to compare.",
    "Ce fichier n'existe plus. Récupère-le d'abord.": "This file no longer exists. Recover it first.",
    "un seul changement annulé : {f}": "a single change undone: {f}",
    "C'est annulé. Le reste du fichier n'a pas bougé.": "Undone. The rest of the file didn't move.",
    "Il faut la demande et au moins un permis.": "The request and at least one permission are needed.",
    "Tâche {t} commencée. Fais le travail, puis appelle verifier avec tache={u} avant de répondre.": "Task {t} started. Do the work, then call verifier with tache={u} before you answer.",
    "Les permis de cette tâche sont déjà fixés. Une IA ne peut pas les élargir après coup.": "This task's permissions are already set. An AI can't widen them afterwards.",
    "Version non prise en charge": "Unsupported version",
    "Outil inconnu : {n}": "Unknown tool: {n}",
    "Argument manquant ou invalide : {e}": "Missing or invalid argument: {e}",
    "Méthode inconnue : {m}": "Unknown method: {m}",
    "JSON illisible": "Unreadable JSON",
    "Problème interne : {e}": "Internal problem: {e}",
    "Appelle verifier avec tache={t} (outil Rembobine) avant de répondre.": "Call verifier with tache={t} (Rembobine tool) before you answer.",
    "Appelle verifier (outil Rembobine) avec tache={t} et permis= seulement ce que la demande autorisait, puis corrige ce qui dépasse.": "Call verifier (Rembobine tool) with tache={t} and permis= only what the request allowed, then fix what goes beyond it.",
    "Des fichiers ont changé dans {d} ({n}) sans vérification. {q~}": "Files changed in {d} ({n}) without a check. {q}",
    "Rembobine : {x~}": "Rembobine: {x}",
    "{f} est illisible. Je n'y ai pas touché.": "{f} can't be read. I didn't touch it.",
    "Claude Code n'est pas installé, ou introuvable sur cet ordinateur.": "Claude Code isn't installed, or can't be found on this computer.",
    "Claude Code a refusé : {e}": "Claude Code refused: {e}",
    "{n~} est débranché. Quitte-le complètement, puis rouvre-le.": "{n} is disconnected. Quit it completely, then open it again.",
    "{n~} est branché. Quitte-le complètement, puis rouvre-le.": "{n} is connected. Quit it completely, then open it again.",
    "Claude (application)": "Claude (app)",
    "À coller dans la configuration MCP de ton IA :": "Paste this into your AI's MCP configuration:",
    "Plus simple : brancher claude-code, brancher claude ou brancher cursor": "Simpler: connect claude-code, connect claude or connect cursor",
    "Ajouter l'outil Rembobine dans {f}, avec deux déclencheurs :": "Add the Rembobine tool to {f}, with two triggers:",
    "Ajouter l'outil Rembobine dans {f}.": "Add the Rembobine tool to {f}.",
    "Retirer l'outil Rembobine dans {f}.": "Remove the Rembobine tool from {f}.",
    "- ta demande est notée, sur cet ordinateur seulement, dans un dossier surveillé ;": "- your request is written down, on this computer only, in a watched folder;",
    "- Claude doit faire vérifier ses changements avant de terminer.": "- Claude must have its changes checked before it finishes.",
    "Copié. Colle-le dans les réglages MCP de ton IA.": "Copied. Paste it into your AI's MCP settings.",
    "IA inconnue.": "Unknown AI.",
    "dépassement": "not permitted",
    "non vérifié": "not checked",
    "rien changé": "no change",
    "vérifié": "verified",
    "incomplet": "incomplete",
    "C'est remis. Les changements permis sont restés.": "Put back. The permitted changes stayed.",
    "L'application est seulement pour Mac.": "The app is for Mac only.",
    "Le Mac n'a pas pu fabriquer l'application : {e}": "The Mac couldn't build the app: {e}",
    "Rembobine garde une copie des fichiers que tu lui demandes de surveiller.": "Rembobine keeps a copy of the files you ask it to watch.",
    "Signature locale refusée : {e}": "Local signature refused: {e}",
    "Une autre application porte déjà ce nom : {c}": "Another app already has this name: {c}",
    "Application fabriquée : {a}": "App built: {a}",
    "{n} fichiers viennent de disparaître de {d}. Ouvre Rembobine pour les récupérer.": "{n} files just disappeared from {d}. Open Rembobine to recover them.",
    "Dossier supprimé ! Ses fichiers sont récupérables.": "Folder deleted! Its files can be recovered.",
    "Accès refusé par l'ordinateur": "The computer refused access",
    "{n} fichier(s) sans copie à jour (illisibles ou ouverts)": "{n} file(s) without an up-to-date copy (unreadable or open)",
    "créé puis supprimé": "created then deleted",
    "remis pareil": "put back as it was",
    "déplacé vers {d}": "moved to {d}",
    "Ce dossier ne peut pas être ouvert.": "This folder can't be opened.",
    "Copie de départ en cours...": "Making the first copy...",
    "{d} est maintenant surveillé.": "{d} is now being watched.",
    "Surveillance arrêtée pour ce dossier. L'historique est gardé.": "Watching stopped for this folder. The history is kept.",
    "Double arrêté. Les fichiers déjà copiés restent sur l'autre disque.": "Second copy stopped. Files already copied stay on the other disk.",
    "Double activé. La première copie se fait dans les 30 prochaines secondes.": "Second copy is on. The first copy will be made within 30 seconds.",
    "⚠ C'est le même disque que tes fichiers : si ce disque meurt, tout est perdu.": "⚠ This is the same disk as your files: if it dies, everything is lost.",
    "Rembobine surveillera dès l'ouverture de ta session.": "Rembobine will watch as soon as you log in.",
    "Durée inconnue.": "Unknown duration.",
    "L'historique sera gardé pour toujours.": "The history will be kept forever.",
    "L'historique sera gardé {j} jours.": "The history will be kept for {j} days.",
    "Rembobine est dans {a}. Ferme le Terminal, puis ouvre l'application.": "Rembobine is in {a}. Close the Terminal, then open the app.",
    "Apparence inconnue.": "Unknown look.",
    "Langue inconnue.": "Unknown language.",
    "Langue : {l}": "Language: {l}",
    "Dossier inconnu.": "Unknown folder.",
    "Cette session vient d'un autre dossier.": "This session comes from another folder.",
    "Cette adresse n'est plus bonne. Rouvre Rembobine.": "This address no longer works. Open Rembobine again.",
    "Inconnu": "Unknown",
    "Problème inattendu : {e}": "Unexpected problem: {e}",
    "Demande illisible": "Unreadable request",
    "Rembobine est ouvert ici : {a}": "Rembobine is open here: {a}",
    "Serveur sans écran : sur ton ordinateur, lance d'abord\n  ssh -L {p}:127.0.0.1:{q} utilisateur@serveur\npuis ouvre l'adresse ci-dessus.": "Server without a screen: on your own computer, first run\n  ssh -L {p}:127.0.0.1:{q} user@server\nthen open the address above.",
    "Laisse cette invite ouverte. Ctrl+C pour arrêter.": "Leave this window open. Ctrl+C to stop.",
    "Erreur : {e~}": "Error: {e}",
    "Appuie sur Entrée pour fermer.": "Press Enter to close.",
    "Arrêté.": "Stopped.",
    "Rembobine contrôle ce que tu changes vraiment dans les fichiers de l'utilisateur. AVANT de modifier un dossier surveillé, appelle commencer avec la demande de l'utilisateur mot pour mot et les permis les plus étroits possible. APRÈS, appelle verifier. Ne dis jamais que c'est fait avant d'avoir reçu VÉRIFIÉ. En cas de DÉPASSEMENT, appelle corriger puis revérifie, ou explique ce qui reste.": "Rembobine checks what you really change in the user's files. BEFORE changing a watched folder, call commencer with the user's request word for word and the narrowest permissions possible. AFTER, call verifier. Never say it's done before you have received VERIFIED. If you get NOT PERMITTED, call corriger and check again, or explain what remains.",
    "Ce que la demande autorise à changer, le plus étroit possible. Exemples : \"budget.xlsx#Budget!B2\", \"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"lettre.docx#P2\", \"rapport.txt\" (créer ou modifier), \"photos/*\", \"supprimer:vieux.txt\". Un renommage demande supprimer:ancien et nouveau.": "What the request allows to change, as narrow as possible. Examples: \"budget.xlsx#Budget!B2\", \"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"letter.docx#P2\", \"report.txt\" (create or change), \"photos/*\", \"delete:old.txt\". A rename needs delete:old and new.",
    "Seulement si la tâche n'en a pas encore. Ce que la demande autorise à changer, le plus étroit possible. Exemples : \"budget.xlsx#Budget!B2\", \"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"lettre.docx#P2\", \"rapport.txt\" (créer ou modifier), \"photos/*\", \"supprimer:vieux.txt\". Un renommage demande supprimer:ancien et nouveau.": "Only if the task has none yet. What the request allows to change, as narrow as possible. Examples: \"budget.xlsx#Budget!B2\", \"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"letter.docx#P2\", \"report.txt\" (create or change), \"photos/*\", \"delete:old.txt\". A rename needs delete:old and new.",
    "Commencer une tâche": "Start a task",
    "À appeler avant de toucher aux fichiers. Note la demande et ce qui a le droit de changer. Renvoie le numéro de tâche.": "Call before touching any file. Records the request and what is allowed to change. Returns the task number.",
    "Chemin complet du dossier surveillé.": "Full path of the watched folder.",
    "La demande de l'utilisateur, mot pour mot.": "The user's request, word for word.",
    "Vérifier avant de dire que c'est fait": "Check before saying it's done",
    "Compare ce qui a vraiment changé avec ce qui était permis : cellule par cellule pour Excel, ligne par ligne pour le texte. À appeler avant de répondre à l'utilisateur.": "Compares what really changed with what was permitted: cell by cell for Excel, line by line for text. Call before answering the user.",
    "Remettre ce qui dépasse": "Put back what wasn't permitted",
    "Remet seulement tes changements non permis et garde les permis. Annulable par l'utilisateur.": "Puts back only your changes that weren't permitted and keeps the permitted ones. The user can undo it.",
    "Identifiants donnés par verifier. Vide : tous les dépassements.": "Identifiers given by verifier. Empty: every change that wasn't permitted.",
}


def langue_systeme():
    try:
        if sys.platform == "darwin":
            r = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
            m = re.search(r"[a-z]{2}", r.stdout)
            if m:
                return "fr" if m[0] == "fr" else "en"
        if os.name == "nt":
            import ctypes
            return "fr" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0C else "en"
    except (OSError, subprocess.SubprocessError, AttributeError):
        pass
    v = next((os.environ[x] for x in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(x)), "")
    return "fr" if v.lower().startswith("fr") else "en"


def choisir_langue(db):
    """Fixe la langue d'affichage. Une installation d'avant la v13 reste en français."""
    global LANGUE, SYSTEME
    if os.environ.get("REMBOBINE_LANGUE") in ("fr", "en"):
        LANGUE = os.environ["REMBOBINE_LANGUE"]
        return
    v = reglage(db, "langue")
    if not v:
        v = "fr" if db.execute("SELECT 1 FROM dossiers").fetchone() else "auto"
        regler(db, "langue", v)
    if v not in ("fr", "en"):
        SYSTEME = SYSTEME or langue_systeme()
        v = SYSTEME
    if v != LANGUE:
        LANGUE = v


SYSTEME = None


@functools.lru_cache(1)
def modeles():
    out = []
    for fr, en in TEXTES.items():
        if "{" in fr:
            bouts = re.split(r"\{(\w+~?)\}", fr)
            motif = "".join(re.escape(x) if i % 2 == 0 else (r"(?P<k>\d+)" if x == "k" else f"(?P<{x.rstrip('~')}>.*?)") for i, x in enumerate(bouts))
            out.append((sum(map(len, bouts[::2])), re.compile(motif, re.S), [x[:-1] for x in bouts[1::2] if x.endswith("~")], en.replace("~}", "}")))
    return sorted(out, key=lambda x: -x[0])


@functools.lru_cache(8192)
def en_anglais(s):
    """La traduction, ou None si ce texte n'est pas à nous."""
    if s in TEXTES:
        return TEXTES[s]
    for _, motif, suite, en in modeles():
        m = motif.fullmatch(s)
        if m:
            g = m.groupdict()
            for k in suite:
                g[k] = tr(g[k])
            return re.sub(r"\{(\w+)\}", lambda x: g[x[1]], en)
    return None


def tr(s):
    if LANGUE != "en" or not isinstance(s, str) or not s.strip():
        return s
    nu_ = s.strip()
    t = en_anglais(nu_)
    if t is None and "\n" in nu_:
        return "\n".join(tr(l) for l in s.split("\n"))
    if t is None:                               # plusieurs phrases à la suite
        l = [en_anglais(x) for x in re.split(r"(?<=\.)\s(?=[«\d])", nu_)]
        t = " ".join(l) if len(l) > 1 and None not in l else None
    return s if t is None else s[:len(s) - len(s.lstrip())] + t + s[len(s.rstrip()):]


CHAMPS = {"messages", "erreur", "phrases", "phrase", "ecarts", "statut", "verbe_dit", "titre", "note", "title", "description",
          "instructions", "message", "text"}


def tr_tout(x, cle=None):
    """Traduit une réponse, seulement dans les champs écrits par Rembobine : jamais un nom de fichier."""
    if isinstance(x, dict):
        return {k: tr_tout(v, k) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [tr_tout(v, cle) for v in x]
    return tr(x) if cle in CHAMPS else x


def oui(question):
    return input(tr(question)).strip().lower() in ("o", "oui", "y", "yes")


# les commandes ont aussi un nom anglais, dans les deux langues
COMMANDES_EN = {"window": "fenetre", "watch": "surveiller", "deleted": "supprimes", "recover": "recuperer", "run": "lancer", "list": "liste",
                "show": "voir", "undo": "annuler", "before": "avant", "backup": "double", "resume": "reprendre", "startup": "demarrage",
                "app": "application", "quit": "quitter", "connect": "brancher", "checks": "controles", "clean": "nettoyer",
                "forget": "oublier", "salvage": "retrouver", "language": "langue", "live": "direct", "protect": "intouchable", "rehearsal": "repetition", "accept": "accepter", "reject": "refuser"}
OPTIONS_EN = {"--all": "--tout", "--search": "--chercher", "--count": "--nombre", "--yes": "--oui", "--file": "--fichier", "--force": "--forcer",
              "--only": "--seulement", "--restore": "--remettre", "--days": "--jours", "--remove": "--retirer", "--no-browser": "--sans-navigateur", "--without-copy": "--sans-copie", "--to": "--vers", "--number": "--numero"}


def en_francais(argv):
    if not argv:
        return argv
    c = COMMANDES_EN.get(argv[0], argv[0])
    if argv[0] == "rehearsal" and len(argv) > 2:
        argv = [*argv[:2], {"on": "oui", "yes": "oui", "off": "non", "no": "non"}.get(argv[2], argv[2]), *argv[3:]]
    if argv[0] == "startup" and len(argv) > 1:
        argv = [argv[0], {"on": "oui", "yes": "oui", "off": "non", "no": "non"}.get(argv[1], argv[1]), *argv[2:]]
    if c == "lancer":                           # après le dossier, c'est la commande de l'utilisateur
        return [c, *argv[1:]]
    return [c, *(OPTIONS_EN.get(x.split("=")[0], x.split("=")[0]) + (x[len(x.split("=")[0]):]) if x.startswith("--") else x for x in argv[1:])]


AIDE_EN = """Rembobine: let an AI work on your files, and go back if you need to.

Works with Python 3.9 or later, nothing else to install.

  python rembobine.py                              opens the window and watches (all in one)

The same things as commands, for a server or if something goes wrong:

  python rembobine.py watch FOLDER...              keeps watching (Ctrl+C to stop)
  python rembobine.py deleted [FOLDER]             lists deleted files (--search WORD)
  python rembobine.py recover FOLDER FILE          recovers a deleted file or subfolder
  python rembobine.py run FOLDER -- COMMAND        runs an AI and records everything it changes
  python rembobine.py list                         shows the sessions
  python rembobine.py show SESSION                 explains what changed
  python rembobine.py undo SESSION                 undoes a session (or --file NAME)
  python rembobine.py versions FOLDER FILE         every version of a file (--restore NUMBER)
  python rembobine.py before FOLDER 14:31          puts the whole folder back as it was at that time
  python rembobine.py backup DISK                  keeps a second copy on another disk
  python rembobine.py resume DISK                  brings the history back from that second copy
  python rembobine.py startup on                   watches as soon as you log in
  python rembobine.py app                          builds the Mac app
  python rembobine.py connect claude-code          the AI must have its work checked before it says "done"
  python rembobine.py connect                      the same for another AI (MCP)
  python rembobine.py checks [TASK]                shows the checks
  python rembobine.py clean --days 30              deletes old history
  python rembobine.py salvage                      after a damaged journal: lists the copies it no longer knows (--to FOLDER to take them back)
  python rembobine.py forget FOLDER FILE           deletes a file's history for good
  python rembobine.py service FOLDER...            prepares automatic start (Linux server)
  python rembobine.py live [FOLDER]                shows changes as they happen
  python rembobine.py rehearsal FOLDER on          the AI works on a copy, you accept afterwards (accept N, reject N)
  python rembobine.py protect PATH                 forbids AIs to change this folder (--remove to allow)
  python rembobine.py language auto|fr|en          changes the language

Copies are kept in ~/.rembobine (or in the folder set by REMBOBINE_DEPOT).
"""


class Transaction:
    """Une seule instance de retour écrit à la fois."""
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, t, *_):
        self.db.execute("ROLLBACK" if t else "COMMIT")


def objet(h):
    return DEPOT / "objets" / h[:2] / h


def empreinte(chemin):
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def signature(s):
    return (s.st_size, s.st_mtime_ns, s.st_ctime_ns)


PLEIN = ("Disque plein ou presque : les nouveaux changements ne sont plus copiés. "
         "Libère de la place, ou lance : rembobine.py nettoyer --jours 7")
REFUSES = {}                    # chemin -> signature : évite de relire un gros fichier à chaque passage


def deja_copie(chemin):
    """Plus de place : on accepte quand même un fichier dont la copie existe déjà."""
    debut = signature(os.stat(chemin))
    if REFUSES.get(str(chemin)) == debut:
        raise DisquePlein(PLEIN)
    h, fin = empreinte(chemin), os.stat(chemin)
    if signature(fin) != debut:
        return None
    o = objet(h)
    if o.exists() and o.stat().st_size == fin.st_size:
        return h, fin
    REFUSES[str(chemin)] = debut
    raise DisquePlein(PLEIN)


def copier(chemin):
    """Copie le fichier dans le dépôt. Renvoie (hash, stat), ou None s'il change pendant la copie."""
    if shutil.disk_usage(DEPOT).free - os.path.getsize(chemin) < RESERVE:
        return deja_copie(chemin)
    h = hashlib.sha256()
    fd, tmp = tempfile.mkstemp(dir=DEPOT, prefix="copie-")
    try:
        with os.fdopen(fd, "wb") as sortie, open(chemin, "rb") as entree:
            debut = os.stat(chemin)
            for bloc in iter(lambda: entree.read(1 << 20), b""):
                h.update(bloc)
                sortie.write(bloc)
            sortie.flush()
            os.fsync(sortie.fileno())           # sur le disque pour de vrai avant d'être noté
        fin = os.stat(chemin)
        if signature(debut) != signature(fin):
            return None
        cible = objet(h.hexdigest())
        # une copie coupée par une panne n'a pas la bonne taille : on la remplace
        if not cible.exists() or cible.stat().st_size != os.path.getsize(tmp):
            cible.parent.mkdir(exist_ok=True)
            os.replace(tmp, cible)
        return h.hexdigest(), fin
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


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


# ---------------------------------------------------------------- expliquer les changements

def lire_zip(z, nom):
    if z.getinfo(nom).file_size > 50_000_000:
        raise ValueError("trop gros")
    return ET.fromstring(z.read(nom))


def nu(e):
    return e.tag.rsplit("}", 1)[-1]


def texte(e):
    return "".join(x.text or "" for x in e.iter() if nu(x) == "t")


def paragraphes(chemin):
    with zipfile.ZipFile(chemin) as z:
        return [texte(p) for p in lire_zip(z, "word/document.xml").iter() if nu(p) == "p"]


def lignes_texte(chemin):
    if os.path.getsize(chemin) > 2_000_000:
        return None
    b = Path(chemin).read_bytes()
    if b"\0" in b:
        return None
    return b.decode("utf-8", "replace").splitlines()


def expliquer(nom, a, b, maxi=25):
    ext = nom.lower().rsplit(".", 1)[-1]
    try:
        if ext in ("xlsx", "xlsm"):
            out = [(f"{k[0]} {k[1]} : {x} → {y}" if k[0] != "perdu" else f"{k[1]} : {x} → {y}") + (f" ({n})" if n else "")
                   for k, x, y, n in ecarts_xlsx(lire_classeur(objet(a)), lire_classeur(objet(b)))]
            out = out or ["aucune valeur changée (mise en forme ou autre)"]
        else:
            lire = paragraphes if ext == "docx" else lignes_texte
            x, y = lire(objet(a)), lire(objet(b))
            if x is None or y is None:
                return ["contenu changé (pas de détail pour ce type de fichier)"]
            out = [l for l in difflib.unified_diff(x, y, lineterm="", n=0)
                   if not l.startswith(("---", "+++", "@@"))]
            out = out or ["aucun texte changé (mise en forme ou autre)"]
    except Exception:
        return ["contenu changé (impossible de lire le détail)"]
    return out[:maxi] + ([f"... et {len(out) - maxi} autres différences"] if len(out) > maxi else [])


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


# ---------------------------------------------------------------- contrôle du travail d'une IA
#
# Une tâche = la demande + ce qui a le droit de changer. On compare ensuite avec la réalité.
# Permis : "rapport.txt"               ce fichier peut être créé ou modifié
#          "budget.xlsx#Budget!B2:B5"  seulement ces cellules
#          "notes.txt#L3-L5"           seulement ces lignes (numéros d'avant le travail)
#          "lettre.docx#P2"            seulement ce paragraphe
#          "photos/*"                  tous les fichiers de ce dossier
#          "supprimer:vieux.txt"       ce fichier peut disparaître

ZONES = {"xlsx": "xlsx", "xlsm": "xlsx", "docx": "docx"}
REF = re.compile(r"\$?([A-Z]{1,3})\$?(\d{1,7})")


def col(lettres):
    n = 0
    for c in lettres:
        n = n * 26 + ord(c) - 64
    return n


def lettre(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def decaler(formule, dc, dl):
    """Déplace les références relatives d'une formule partagée, comme Excel le fait."""
    def un(m):
        c, l = m.group(2), int(m.group(4))
        return (m.group(1) + (c if m.group(1) else lettre(col(c) + dc))
                + m.group(3) + str(l if m.group(3) else l + dl))
    morceaux = re.split(r'("(?:[^"]|"")*"|\'(?:[^\']|\'\')*\')', formule)
    return "".join(x if i % 2 else re.sub(r"(?<![A-Za-z0-9_.])(\$?)([A-Z]{1,3})(\$?)(\d{1,7})(?![A-Za-z0-9_(.])", un, x)
                   for i, x in enumerate(morceaux))


def lire_classeur(chemin):
    """Cellules {(feuille, ref): (formule, valeur, type)}, et tout ce qui peut se perdre en route."""
    r = {"cellules": {}, "styles": {}, "feuilles": {}, "parts": {}, "pieces": {}, "noms": {}}
    with zipfile.ZipFile(chemin) as z:
        noms = set(z.namelist())
        mots = ["".join(t.text or "" for x in e for t in ([x] if nu(x) == "t" else x if nu(x) == "r" else [])
                        if nu(t) == "t") for e in lire_zip(z, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in noms else []
        liens = {e.get("Id"): e.get("Target") for e in lire_zip(z, "xl/_rels/workbook.xml.rels")}
        for f in lire_zip(z, "xl/workbook.xml").iter():
            if nu(f) == "definedName":
                r["noms"][f.get("name")] = f.text
            if nu(f) != "sheet":
                continue
            cible = liens[next(v for k, v in f.attrib.items() if k.endswith("}id"))]
            cible = cible.lstrip("/") if cible.startswith("/") else "xl/" + cible
            if cible not in noms:
                continue
            nom = f.get("name")
            r["feuilles"][nom], r["parts"][nom] = f.get("state") or "visible", cible
            partagees = {}
            for c in lire_zip(z, cible).iter():
                if nu(c) in ("conditionalFormatting", "dataValidation", "mergeCell"):
                    genre = {"conditionalFormatting": "mise en forme conditionnelle",
                             "dataValidation": "validation de données", "mergeCell": "cellules fusionnées"}[nu(c)]
                    r["pieces"][genre] = r["pieces"].get(genre, 0) + 1
                if nu(c) != "c":
                    continue
                v = next((x.text for x in c if nu(x) == "v"), None)
                fx = next((x for x in c if nu(x) == "f"), None)
                t = c.get("t") or "n"
                if t == "s":
                    v, t = (mots[int(v)] if v is not None else None), "str"
                elif t == "inlineStr":
                    v, t = texte(c), "str"
                formule = None
                if fx is not None:
                    formule = fx.text
                    ici = REF.match(c.get("r"))
                    if fx.get("t") == "shared":
                        if formule:
                            partagees[fx.get("si")] = (formule, col(ici[1]), int(ici[2]))
                        elif fx.get("si") in partagees:
                            m, mc, ml = partagees[fx.get("si")]
                            formule = decaler(m, col(ici[1]) - mc, int(ici[2]) - ml)
                if formule or v not in (None, ""):
                    r["cellules"][(nom, c.get("r"))] = (formule, v, t)
                    if c.get("s"):
                        r["styles"][(nom, c.get("r"))] = int(c.get("s"))
        for genre, motif in (("graphique", r"xl/charts/chart\d+\.xml"), ("image", r"xl/media/"),
                             ("tableau croisé", r"xl/pivotTables/pivotTable"), ("macro", r"xl/vbaProject\.bin"),
                             ("objet incorporé", r"xl/embeddings/")):
            n = sum(1 for x in noms if re.match(motif, x))
            if n:
                r["pieces"][genre] = n
        n = sum(len(re.findall(rb"<(?:\w+:)?(?:twoCell|oneCell|absolute)Anchor\b", z.read(x)))
                for x in noms if re.match(r"xl/drawings/drawing\d+\.xml", x))
        if n:
            r["pieces"]["dessin, forme ou graphique placé"] = n
    return r


def pareil(a, b):
    if a == b or (a or "") == (b or ""):
        return True
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1, abs(float(a)))
    except (TypeError, ValueError):
        return False


def montrer(c):
    if not c:
        return "(vide)"
    return "=" + c[0] if c[0] else str(c[1])


def ecarts_xlsx(a, b):
    """[(clé, avant, après, remarque)] entre deux classeurs déjà lus. Un simple recalcul n'est pas un écart."""
    out = []
    for k in dict.fromkeys([*a["cellules"], *b["cellules"]]):
        x, y = a["cellules"].get(k), b["cellules"].get(k)
        fx, fy = (x or (None,))[0], (y or (None,))[0]
        if fx or fy:
            if (fx or "").replace(" ", "") != (fy or "").replace(" ", ""):
                out.append((k, montrer(x), montrer(y), "formule remplacée par une valeur fixe" if fx and y and not fy else ""))
        elif not pareil(x and x[1], y and y[1]) or (x and y and (x[2] == "str") != (y[2] == "str")):
            texte_ = x and y and x[2] != "str" and y[2] == "str"
            out.append((k, montrer(x), montrer(y), "nombre changé en texte" if texte_ else ""))
    for f in dict.fromkeys([*a["feuilles"], *b["feuilles"]]):
        x, y = a["feuilles"].get(f, "(absente)"), b["feuilles"].get(f, "(absente)")
        if x != y:
            out.append((("feuille", f), x, y, ""))
    for g, n in a["pieces"].items():
        if b["pieces"].get(g, 0) < n:
            out.append((("perdu", g), str(n), str(b["pieces"].get(g, 0)), "perdu"))
    for g in dict.fromkeys([*a["noms"], *b["noms"]]):
        if a["noms"].get(g) != b["noms"].get(g):
            out.append((("nom défini", g), a["noms"].get(g) or "(absent)", b["noms"].get(g) or "(absent)", ""))
    return out


def blocs(a, b):
    """Différences entre deux listes de lignes, une ligne à la fois quand c'est possible."""
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                yield ("replace", i1 + k, i1 + k + 1, j1 + k, j1 + k + 1)
        else:
            yield (op, i1, i2, j1, j2)


def lire_lignes(chemin):
    b = Path(chemin).read_bytes()
    if len(b) > 2_000_000 or b"\0" in b:
        raise Erreur("ce fichier ne se compare pas ligne par ligne")
    l = re.split(r"(?<=\n)", b.decode("utf-8"))
    l = l[:-1] if l[-1] == "" else l
    if len(l) > 20_000:
        raise Erreur("ce fichier est trop long pour être comparé ligne par ligne")
    return l


def genre_de(chemin):
    return ZONES.get(chemin.lower().rsplit(".", 1)[-1], "texte")


def lire_permis(racine, brut):
    p = str(brut).strip()
    supp = p.lower().startswith(("supprimer:", "delete:"))
    p = p.split(":", 1)[1].strip() if supp else p
    zone = None
    if "#" in p and not (racine / p).exists():
        p, zone = p.rsplit("#", 1)
    p = p.replace("\\", "/") if os.name == "nt" else p
    if os.path.isabs(p):
        try:
            p = Path(p).resolve().relative_to(racine.resolve()).as_posix()
        except ValueError:
            raise Erreur(f"« {p} » n'est pas dans le dossier surveillé.")
    p = p[2:] if p.startswith("./") else p
    if not p or ".." in p.split("/"):
        raise Erreur(f"Permis non compris : « {brut} »")
    if p.endswith("/"):
        p += "*"
    r = {"brut": str(brut).strip(), "motif": p, "supprimer": supp, "zone": None}
    if zone is None:
        return r
    g, z = genre_de(p), zone.strip()
    if g == "xlsx":
        feuille, _, plage = z.rpartition("!")
        feuille = feuille.strip("'").replace("''", "'")
        plage = plage.replace("$", "").upper()
        m = re.fullmatch(r"([A-Z]{0,3})(\d*)(?::([A-Z]{0,3})(\d*))?", plage)
        if not m or not (m[1] or m[2]):
            raise Erreur(f"Cellules non comprises : « {zone} ». Exemple : Budget!B2:B5")
        if not feuille and (racine / p).is_file():
            try:
                fs = list(lire_classeur(racine / p)["feuilles"])
            except Exception:
                raise Erreur(f"« {p} » ne peut pas être lu comme un classeur Excel.")
            if len(fs) != 1:
                raise Erreur(f"Précise la feuille : {', '.join(fs)}. Exemple : {fs[0] if fs else 'Feuil1'}!B2")
            feuille = fs[0]
        c1, l1, c2, l2 = m[1], m[2], m[3], m[4]
        if m[3] is None and m[4] is None:
            c2, l2 = c1, l1
        cs = sorted((col(c1) if c1 else 1, col(c2) if c2 else 16384))
        ls = sorted((int(l1) if l1 else 1, int(l2) if l2 else 1048576))
        r["zone"] = [feuille, cs[0], ls[0], cs[1], ls[1]]
    else:
        m = re.fullmatch(r"[LP]?(\d+)(?:\s*-\s*[LP]?(\d+))?", z.upper())
        if not m:
            raise Erreur(f"Zone non comprise : « {zone} ». Exemple : L3-L5")
        r["zone"] = sorted((int(m[1]), int(m[2] or m[1])))
    return r


def dans_zone(genre, zone, cle):
    if genre == "xlsx":
        if len(cle) != 2 or cle[0] != zone[0] or not REF.fullmatch(cle[1]):
            return False
        m = REF.fullmatch(cle[1])
        return zone[1] <= col(m[1]) <= zone[3] and zone[2] <= int(m[2]) <= zone[4]
    i1, i2 = cle                                # lignes d'avant, comptées à partir de 0
    return (zone[0] - 1 <= i1 <= zone[1]) if i1 == i2 else (zone[0] - 1 <= i1 and i2 <= zone[1])


def details(chemin, avant, apres, zones):
    """Chaque écart dans un fichier, avec le droit ou non d'exister."""
    g, out = genre_de(chemin), []
    if g == "xlsx":
        A, B = Classeur(avant), Classeur(apres)
        for cle, x, y, note in ecarts_xlsx(A.c, B.c):
            nom = f"{cle[0]}!{cle[1]}" if REF.fullmatch(cle[1]) and cle[0] not in ("feuille", "perdu", "nom défini") \
                else f"{cle[0]} : {cle[1]}"
            out.append({"id": f"{chemin}#{nom}", "avant": x, "apres": y, "note": note, "cle": list(cle), "phrase": phrase_case(A, B, cle, x, y, note),
                        "permis": any(dans_zone(g, z, cle) for z in zones)})
        return out
    a, b = (paragraphes(objet(avant)), paragraphes(objet(apres))) if g == "docx" else \
        (lire_lignes(objet(avant)), lire_lignes(objet(apres)))
    s = "P" if g == "docx" else "L"
    for op, i1, i2, j1, j2 in blocs(a, b):
        if op != "equal":
            ou = f"{s}{i1 + 1}" + (f"-{s}{i2}" if i2 > i1 + 1 else "") if i2 > i1 else f"après {s}{i1}"
            out.append({"id": f"{chemin}#{ou}", "avant": "".join(a[i1:i2]).rstrip("\n") or "(rien)",
                        "apres": "".join(b[j1:j2]).rstrip("\n") or "(rien)", "note": "", "cle": [i1, i2],
                        "phrase": phrase_texte("".join(a[i1:i2]), "".join(b[j1:j2]), "paragraphe" if g == "docx" else "ligne"),
                        "permis": any(dans_zone(g, z, (i1, i2)) for z in zones)})
    return out


def dernier_id(db, d):
    return db.execute("SELECT coalesce(max(id),0) FROM changements WHERE dossier=?", (d,)).fetchone()[0]


# Un dossier intouchable : aucune IA n'a le droit de le changer, quoi que dise la demande.
# Claude Code et Codex sont arrêtés avant d'agir ; pour les autres, c'est vu et réparé à la vérification.

def refuser_interdits(db, d, lus):
    non = interdits(db, d["id"])
    for p in lus:
        if sous(p["motif"], non):
            raise Erreur(f"« {p['motif']} » est intouchable : l'utilisateur interdit aux IA de le changer. Dis-le-lui, et demande-lui de lever l'interdiction s'il le veut.")


def interdits(db, did):
    return {l["chemin"] for l in db.execute("SELECT chemin FROM interdits WHERE dossier=?", (did,))}


LIRE_SEULEMENT = {"ls", "cat", "head", "tail", "grep", "rg", "wc", "stat", "diff", "cmp", "file", "du", "tree", "less", "more", "echo", "pwd",
                  "cd", "which", "sort", "uniq", "cut", "jq", "md5", "md5sum", "shasum", "sha256sum", "basename", "dirname", "realpath", "open"}
EFFACE_AUTOUR = {"rm", "mv", "find", "shred", "chmod", "chown", "rsync", "trash"}


def commande_touche(cmd, cwd, prot, sauf=()):
    """Le premier endroit intouchable que cette commande pourrait changer, sinon None. Dans le doute, c'est oui."""
    def dans(x):
        return dessous(x, prot, sauf)

    def cite(t, ici):
        for p in prot:
            for c in sauf:
                if c.startswith(p + os.sep):
                    t = t.replace(c, "").replace(os.path.relpath(c, ici), "")
            rel = os.path.relpath(p, ici)
            if p in t or (not rel.startswith("..") and len(rel) > 2 and re.search(r"(?<![\w-])" + re.escape(rel) + r"(?![\w-])", t)):
                return p
        return None
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""
        mots_ = list(lex)
    except ValueError:
        return cite(cmd, cwd)
    seg, segs = [], []
    for m in mots_ + [";"]:
        if set(m) <= set(";&|()\n") and m:
            segs.append(seg)
            seg = []
        else:
            seg.append(m)
    for seg in segs:
        while seg and (re.match(r"\w+=", seg[0]) or os.path.basename(seg[0]) in ("sudo", "env", "time", "nohup", "command", "exec")):
            seg = seg[1:]
        if not seg:
            continue
        verbe_, suite, vers = os.path.basename(seg[0]), seg[1:], []
        chemins = []
        for i, t in enumerate(suite):
            t = t.split("=", 1)[1] if t.startswith("--") and "=" in t else t
            t = os.path.expandvars(os.path.expanduser(t))
            x = os.path.normpath(os.path.join(cwd, re.split(r"[*?\[]", t)[0] or "."))
            if i and set(suite[i - 1]) <= set("<>&") and ">" in suite[i - 1]:
                vers.append(x)
            if not t.startswith("-"):
                chemins.append((t, os.path.realpath(x) if os.path.exists(x) else x))
        if verbe_ == "cd":
            cwd = chemins[0][1] if chemins else os.path.expanduser("~")
            continue
        for x in vers:
            if dans(os.path.realpath(x) if os.path.exists(x) else x):
                return dans(os.path.realpath(x) if os.path.exists(x) else x)
        lit = verbe_ in LIRE_SEULEMENT or (verbe_ == "git" and suite[:1] and suite[0] in ("status", "diff", "log", "show", "blame")) or \
            (verbe_ == "find" and not {"-delete", "-exec", "-execdir", "-ok"} & set(suite)) or (verbe_ == "sed" and not any(t.startswith("-i") for t in suite))
        if lit:
            continue
        if dans(cwd):
            return dans(cwd)
        for t, x in chemins:
            q = dans(x) or cite(t, cwd) or (next((p for p in prot if p.startswith(x.rstrip(os.sep) + os.sep)), None) if verbe_ in EFFACE_AUTOUR else None)
            if q:
                return q
    return None


def dessous(x, prot, sauf):
    """L'endroit protégé qui contient x. Une copie de répétition est permise, sauf ce qui est intouchable dedans."""
    return next((p for p in prot if (x == p or x.startswith(p + os.sep)) and not any(
        c.startswith(p + os.sep) and (x == c or x.startswith(c + os.sep)) for c in sauf)), None)


def outil_touche(e, prot, sauf=()):
    """Le même jugement pour un appel d'outil de Claude Code ou de Codex."""
    nom, x, cwd = str(e.get("tool_name", "")), e.get("tool_input") or {}, os.path.realpath(e.get("cwd") or ".")
    if re.fullmatch(r"Read|Grep|Glob|LS|NotebookRead|WebFetch|WebSearch|TodoWrite|Task\w*|view_image|update_plan", nom) or \
            re.search(r"rembobine|(?:^|_)(?:read|list|get|search|view|stat|find)(?:_|$)", nom, re.I):
        return None

    def dans(c):
        c = os.path.normpath(os.path.join(cwd, os.path.expanduser(c)))
        return dessous(os.path.realpath(c), prot, sauf)

    def fouiller(v, cle=""):
        if isinstance(v, dict):
            return next((q for k, w in v.items() for q in [fouiller(w, k)] if q), None)
        if isinstance(v, list):
            if cle in ("command", "cmd", "argv") and all(isinstance(t, str) for t in v):
                return fouiller(v[-1] if len(v) > 2 and v[-2].startswith("-") and "c" in v[-2] else shlex.join(v), "command")
            return next((q for w in v for q in [fouiller(w, cle)] if q), None)
        if not isinstance(v, str):
            return None
        if "*** Begin Patch" in v:
            return next((q for f in re.findall(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", v, re.M) for q in [dans(f.strip())] if q), None)
        if cle in ("command", "cmd", "script"):
            return commande_touche(v, cwd, prot, sauf)
        if re.search(r"path|file|dest|source|target|uri|dir", cle, re.I) and "\n" not in v and len(v) < 2000:
            return dans(v[7:] if v.startswith("file://") else v)
        return None
    return fouiller(x)


def commencer(db, chemin, demande, permis):
    d = trouver_dossier(db, chemin)
    racine = Path(d["chemin"])
    lus = [lire_permis(racine, p) for p in permis]
    refuser_interdits(db, d, lus)
    _, ill = examiner(db, d, complet=True)
    risque = sorted(SANS_PLACE.get(d["id"], set()) | {r for r in ill for p in lus if r == p["motif"] or fnmatch.fnmatchcase(r, p["motif"])})
    if risque:
        raise Erreur(f"{len(risque)} fichiers n'ont pas de copie à jour : {', '.join(risque[:5])}. Si tu les changes, leur contenu actuel sera perdu. "
                     "Ne change rien et dis-le à l'utilisateur : il doit libérer de la place ou fermer ces fichiers.")
    depart, vraie = dernier_id(db, d["id"]), None
    p = db.execute("SELECT * FROM demandes WHERE dossier=? AND quand>? ORDER BY id DESC", (d["id"], time.time() - 3600)).fetchone()
    if p:                                       # la vraie demande, notée par Claude Code, sert de point de départ
        depart, vraie = p["depart"], p["texte"]
    sid = nouvelle_session(db, d, "ia", demande[:80])
    return db.execute("INSERT INTO taches(dossier,session,demande,vraie,permis,depart,debut,statut) VALUES(?,?,?,?,?,?,?,?)",
                      (d["id"], sid, demande, vraie, json.dumps(lus), depart, time.time(), "ouvert")).lastrowid


def trouver_tache(db, tid):
    t = db.execute("SELECT * FROM taches WHERE id=?", (int(tid),)).fetchone()
    if not t:
        raise Erreur(f"La tâche {tid} n'existe pas.")
    return t, db.execute("SELECT * FROM dossiers WHERE id=?", (t["dossier"],)).fetchone()


def juger(db, d, touches, permis):
    """Sépare ce qui était permis de ce qui ne l'était pas. touches = {chemin: (avant, après, mode)}."""
    non = interdits(db, d["id"])
    bons, mauvais = [], []
    for r, (a, b, _) in sorted(touches.items()):
        if a == b:
            continue
        droits = [p for p in permis if fnmatch.fnmatchcase(r, p["motif"]) and p["supprimer"] == (b is None)]
        e = {"id": r, "fichier": r, "avant": "présent" if a else "(absent)", "apres": "présent" if b else "supprimé",
             "note": verbe(a, b), "cle": None}
        if sous(r, non):
            droits, e["note"] = [], f"{e['note']}, intouchable"
        if any(p["zone"] is None for p in droits) or (droits and a is None):
            bons.append({**e, "permis": True})
        elif not droits or b is None:
            if a and b:
                e.update(avant="", apres="", detail=expliquer(r, a, b, 8))
            mauvais.append({**e, "permis": False})
        else:
            try:
                ds = details(r, a, b, [p["zone"] for p in droits])
            except Exception as x:
                mauvais.append({**e, "permis": False, "note": f"modifié, détail illisible ({x})"})
                continue
            for x in ds:
                (bons if x["permis"] else mauvais).append({**x, "fichier": r})
            if not ds:
                bons.append({**e, "permis": True, "note": "réenregistré, même contenu"})
    return bons, mauvais


def evaluer(db, tid):
    t, d = trouver_tache(db, tid)
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    permis = json.loads(t["permis"])
    touches = {}
    for c in db.execute("SELECT * FROM changements WHERE dossier=? AND id>? ORDER BY id", (d["id"], t["depart"])):
        touches.setdefault(c["chemin"], [c["avant"], None, c["mode_avant"]])[1] = c["apres"]
    bons, mauvais = juger(db, d, touches, permis)
    # ce qu'une autre tâche a déjà fait valider n'est pas une faute de celle-ci
    valides = {(e["id"], e["apres"]) for o in db.execute(
        "SELECT rapport FROM taches WHERE dossier=? AND id<>? AND statut='verifie' AND verifie>=?",
        (d["id"], t["id"], t["debut"])) for e in json.loads(o["rapport"])["bons"]}
    ailleurs = []
    if valides:
        reste = []
        for e in mauvais:
            a, b, _ = touches[e["fichier"]]
            if (e["id"], e["apres"]) in valides or (e["cle"] is None and not (a and b) and any(e["id"] == i for i, _ in valides)):
                ailleurs.append(e)
                continue
            if e["cle"] is None and a and b:
                try:
                    ds = details(e["fichier"], a, b, [])
                except Exception:
                    ds = []
                if any((x["id"], x["apres"]) in valides for x in ds):
                    for x in ds:
                        (ailleurs if (x["id"], x["apres"]) in valides else reste).append({**x, "fichier": e["fichier"]})
                    continue
                if any(i == e["id"] for i, _ in valides):
                    ailleurs.append(e)
                    continue
            reste.append(e)
        mauvais = reste
    statut = "depassement" if mauvais else "illisible" if ill else "verifie" if bons else "rien"
    db.execute("UPDATE taches SET statut=?,verifie=?,jusqua=?,rapport=? WHERE id=?",
               (statut, time.time(), dernier_id(db, d["id"]),
                json.dumps({"bons": bons[:5000], "mauvais": mauvais[:200], "nb": [len(bons), len(mauvais)],
                            "illisibles": sorted(ill)[:20]}), t["id"]))
    if statut == "verifie":
        db.execute("UPDATE sessions SET fin=? WHERE id=?", (time.time(), t["session"]))
    return {"statut": statut, "bons": bons, "mauvais": mauvais, "ailleurs": ailleurs, "illisibles": sorted(ill), "touches": touches}


def ech(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def cellule_xml(ref, style, c):
    s = f' s="{style}"' if style else ""
    if not c:
        return f'<c r="{ref}"{s}/>' if style else ""
    formule, v, t = c
    if formule:
        return (f'<c r="{ref}"{s}' + (f' t="{t}"' if t != "n" and v is not None else "") + f"><f>{ech(formule)}</f>"
                + (f"<v>{ech(v)}</v>" if v is not None else "") + "</c>")
    if t == "str":
        return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{ech(v)}</t></is></c>'
    return f'<c r="{ref}"{s}' + (f' t="{t}"' if t != "n" else "") + f"><v>{ech(v)}</v></c>"


def poser(xml, ref, c):
    """Change une seule cellule dans le XML d'une feuille, sans toucher au reste."""
    m = REF.fullmatch(ref)
    colonne, ligne = col(m[1]), int(m[2])
    r = re.search(rf'<row\b(?=[^>]*\sr="{ligne}")[^>]*?(?:/>|>.*?</row>)', xml, re.S)
    if not r:
        if not c:
            return xml
        neuf = f'<row r="{ligne}">{cellule_xml(ref, None, c)}</row>'
        for x in re.finditer(r'<row\b[^>]*\sr="(\d+)"', xml):
            if int(x[1]) > ligne:
                return xml[:x.start()] + neuf + xml[x.start():]
        if re.search(r"<sheetData\s*/>", xml):
            return re.sub(r"<sheetData\s*/>", lambda _: f"<sheetData>{neuf}</sheetData>", xml, count=1)
        if "</sheetData>" not in xml:
            raise Erreur("structure de feuille inconnue")
        return xml.replace("</sheetData>", neuf + "</sheetData>", 1)
    bloc = r[0]
    if bloc.endswith("/>") and "</row>" not in bloc:
        bloc = bloc[:-2] + "></row>"
    vieux = re.search(rf'<c\b(?=[^>]*\sr="{ref}")[^>]*?(?:/>|>.*?</c>)', bloc, re.S)
    if vieux:
        if re.search(r'<f\b[^>]*\st="(?:shared|array|dataTable)"[^>]*\sref=|<f\b[^>]*\sref=', vieux[0]):
            raise Erreur(f"{ref} contient une formule partagée avec d'autres cellules")
        style = re.search(r'^<c\b[^>]*?\ss="(\d+)"', vieux[0])
        bloc = bloc[:vieux.start()] + cellule_xml(ref, style and style[1], c) + bloc[vieux.end():]
    elif c:
        ou = next((x.start() for x in re.finditer(r'<c\b[^>]*\sr="([A-Z]+)\d+"', bloc) if col(x[1]) > colonne),
                  bloc.rindex("</row>"))
        bloc = bloc[:ou] + cellule_xml(ref, None, c) + bloc[ou:]
    return xml[:r.start()] + bloc + xml[r.end():]


def transplanter(avant, apres, garder):
    """Repart du classeur d'origine et n'y met que les cellules permises : tout le reste redevient
    identique, y compris graphiques et mise en forme."""
    a, b = lire_classeur(objet(avant)), lire_classeur(objet(apres))
    neufs = {}
    with zipfile.ZipFile(objet(avant)) as z:
        for feuille, ref in garder:
            if feuille not in a["parts"]:
                raise Erreur(f"la feuille « {feuille} » n'existait pas avant")
            p = a["parts"][feuille]
            neufs[p] = poser(neufs[p] if p in neufs else z.read(p).decode("utf-8"), ref, b["cellules"].get((feuille, ref)))
        if garder:                              # un ancien total affiché serait faux : il sera recalculé
            for p in a["parts"].values():
                x = neufs[p] if p in neufs else z.read(p).decode("utf-8")
                y = re.sub(r"(<f\b[^>]*?(?:/>|>[^<]*</f>))\s*<v>[^<]*</v>", r"\1", x)
                if p in neufs or y != x:
                    neufs[p] = y
        w = z.read("xl/workbook.xml").decode("utf-8")
        if re.search(r"<calcPr\b", w):          # Excel recalcule les totaux à l'ouverture
            w = re.sub(r"<calcPr\b([^>]*?)(/?)>", lambda m: "<calcPr" + re.sub(r'\sfullCalcOnLoad="[^"]*"', "", m[1])
                       + f' fullCalcOnLoad="1"{m[2]}>', w, count=1)
        else:
            for fin in ("</definedNames>", "</externalReferences>", "</functionGroups>", "</sheets>"):
                if fin in w:
                    w = w.replace(fin, fin + '<calcPr calcId="0" fullCalcOnLoad="1"/>', 1)
                    break
        neufs["xl/workbook.xml"] = w
        chaine = "xl/calcChain.xml" in z.namelist()
        if chaine:                              # l'ordre de calcul est refait par Excel
            for p, motif in (("[Content_Types].xml", r"<Override\b[^>]*calcChain[^>]*/>"),
                             ("xl/_rels/workbook.xml.rels", r"<Relationship\b[^>]*calcChain[^>]*/>")):
                neufs[p] = re.sub(motif, "", z.read(p).decode("utf-8"))
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w") as s:
            for i in z.infolist():
                if chaine and i.filename == "xl/calcChain.xml":
                    continue
                contenu = neufs[i.filename].encode("utf-8") if i.filename in neufs else z.read(i.filename)
                s.writestr(i, contenu, compress_type=i.compress_type)
    return tampon.getvalue()


def ranger(contenu):
    fd, tmp = tempfile.mkstemp(dir=DEPOT, prefix="copie-")
    with os.fdopen(fd, "wb") as f:
        f.write(contenu)
    try:
        return copier(tmp)[0]
    finally:
        os.unlink(tmp)


def corriger(db, tid, ids=None):
    """Remet seulement ce qui dépasse. Le reste du travail, et le tien, ne bouge pas."""
    ev = evaluer(db, tid)
    t, d = trouver_tache(db, tid)
    tous = {e["id"]: e for e in ev["mauvais"]}
    inconnus = [i for i in ids or [] if i not in tous]
    if inconnus:
        raise Erreur(f"Pas dans la liste des dépassements : {', '.join(inconnus[:5])}")
    vises = {i: tous[i] for i in (ids or tous)}
    if not vises:
        return ev, []
    plan, rates = {}, []
    for r in dict.fromkeys(e["fichier"] for e in vises.values()):
        a, b, mode = ev["touches"][r]
        if any(e["fichier"] == r and e["cle"] is None for e in vises.values()):
            plan[r] = (a, mode)
            continue
        ecarts = [e for e in ev["bons"] + ev["mauvais"] + ev["ailleurs"] if e["fichier"] == r]
        garder = [tuple(e["cle"]) for e in ecarts if e["id"] not in vises]
        try:
            g = genre_de(r)
            if not garder:
                plan[r] = (a, mode)
                continue
            if g == "docx":
                h = ranger(defaire_docx(a, b, [o[1:] for o in blocs(paragraphes(objet(a)), paragraphes(objet(b)))
                                               if o[0] != "equal" and o[1:3] not in garder]))
            elif g == "xlsx":
                contenu = transplanter(a, b, [k for k in garder if REF.fullmatch(k[1])])
                h = ranger(contenu)
                obtenu = {k for k, *_ in ecarts_xlsx(lire_classeur(objet(a)), lire_classeur(objet(h)))}
                if obtenu != {k for k in garder if REF.fullmatch(k[1])}:
                    raise Erreur("le résultat ne correspond pas à ce qui était prévu")
            else:
                x, y = lire_lignes(objet(a)), lire_lignes(objet(b))
                h = ranger("".join(l for op, i1, i2, j1, j2 in blocs(x, y)
                                   for l in (y[j1:j2] if op != "equal" and (i1, i2) in garder else x[i1:i2])).encode("utf-8"))
            plan[r] = (h, mode)
        except Exception as e:
            rates.append(f"{r} : correction précise impossible ({e}). Rien n'a été touché dans ce fichier.")
    if plan:
        restaurer(db, d, plan, f"correction de la tâche {tid}", set(ev["illisibles"]))
    return evaluer(db, tid), rates


def rapport(ev, tid):
    def ligne(e):
        if e.get("detail"):
            return f"  - {e['id']} : {e['note']}. " + " | ".join(e["detail"][:4])
        s = f"  - {e['id']} : {e['avant']} → {e['apres']}" if e["cle"] is not None else f"  - {e['id']} : {e['note']}"
        return s[:300] + (f" ({e['note']})" if e["cle"] is not None and e["note"] else "")
    l = []
    if ev["statut"] == "verifie":
        l.append(f"VÉRIFIÉ. Tâche {tid} : tout ce qui a changé était permis.")
    elif ev["statut"] == "rien":
        l.append(f"RIEN N'A CHANGÉ dans le dossier pour la tâche {tid}. Ne dis pas que le travail est fait.")
    elif ev["statut"] == "illisible":
        l.append("VÉRIFICATION INCOMPLÈTE : ces fichiers sont ouverts ou illisibles : " + ", ".join(ev["illisibles"][:5]))
    else:
        l.append(f"DÉPASSEMENT. Tâche {tid} : {len(ev['mauvais'])} changement(s) non permis :")
        l += [ligne(e) for e in ev["mauvais"][:40]]
        l.append("Si c'est toi qui les as faits, appelle corriger. Si ce n'est pas toi, l'utilisateur travaille "
                 "peut-être en même temps : n'y touche pas et dis-le-lui.")
    if ev["bons"]:
        l.append("Permis et bien changé :")
        l += [ligne(e) for e in ev["bons"][:40]]
    if ev["ailleurs"]:
        l.append(f"{len(ev['ailleurs'])} changement(s) d'autres tâches déjà vérifiées, laissés tels quels.")
    l.append("Ceci prouve CE QUI a changé, pas que les valeurs sont justes.")
    return "\n".join(l)


# ---------------------------------------------------------------- montrer un changement à un humain
#
# comparer() prépare la vue avant/après et une phrase par changement ; defaire() en annule un seul.

IMAGES = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "webp": "webp", "svg": "svg+xml", "heic": "heic"}


def poids(n):
    for u in ("octets", "ko", "Mo", "Go"):
        if n < 1000 or u == "Go":
            if LANGUE == "en":
                u = {"octets": "bytes", "ko": "KB", "Mo": "MB", "Go": "GB"}[u]
                return f"{n:.0f} {u}" if u == "bytes" or n >= 100 else f"{n:.1f} {u}"
            return f"{n:.0f} {u}" if u == "octets" or n >= 100 else f"{n:.1f} {u}".replace(".", ",")
        n /= 1000


def court(s, n=90):
    s = re.sub(r"[ \t\r\n]+", " ", str(s)).strip()      # garde les espaces insécables des nombres
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def mots(a, b):
    """[[signe, texte]] : ce qui reste (=), part (-) ou arrive (+), mot par mot. None si trop différent."""
    x, y = (re.findall(r"\s+|[\w’']+|[^\w\s]", t) for t in (a, b))
    if len(x) > 3000 or len(y) > 3000:
        return None
    m, out = difflib.SequenceMatcher(None, x, y, autojunk=False), []
    if sum(len("".join(x[i:i + n]).strip()) for i, _, n in m.get_matching_blocks()) < .35 * max(len(a.strip()), len(b.strip()), 1):
        return None
    for op, i1, i2, j1, j2 in m.get_opcodes():
        u, v = "".join(x[i1:i2]), "".join(y[j1:j2])
        if op == "equal":
            if out and i2 < len(x) and j2 < len(y) and not u.strip():    # un espace seul ne coupe pas le changement
                out += [["-", u], ["+", u]]
            else:
                out.append(["=", u])
        else:
            out += [["-", u]] * bool(u) + [["+", v]] * bool(v)
    net, moins, plus = [], "", ""
    for s, t in out + [["=", ""]]:
        if s == "=":
            net += [["-", moins]] * bool(moins) + [["+", plus]] * bool(plus) + [["=", t]] * bool(t)
            moins = plus = ""
        elif s == "-":
            moins += t
        else:
            plus += t
    return net


def phrase_texte(avant, apres, nom="ligne"):
    if not avant.strip() and not apres.strip():
        return "Une ligne vide a bougé."
    if not avant.strip():
        return f"Ajouté : « {court(apres)} »"
    if not apres.strip():
        return f"Supprimé : « {court(avant)} »"
    s = mots(avant, apres)
    if s:
        paires, i = [], 0
        while i < len(s):
            if s[i][0] == "=":
                i += 1
                continue
            u = s[i][1] if s[i][0] == "-" else ""
            i += s[i][0] == "-"
            v = s[i][1] if i < len(s) and s[i][0] == "+" else ""
            i += bool(v)
            paires.append((court(u, 50), court(v, 50)))
        if len(paires) <= 2:
            return " ".join(f"« {u} » devient « {v} »." if u and v else f"« {v} » ajouté." if v else f"« {u} » enlevé." if u
                            else "Un espace a changé." for u, v in paires)
    if max(len(avant.strip()), len(apres.strip())) <= 60:
        return f"« {court(avant)} » devient « {court(apres)} »."
    return "Un paragraphe a été réécrit." if nom == "paragraphe" else "Une ligne a été réécrite."


def formats_cases(chemin):
    """Pour chaque numéro de style : date, pourcentage, argent... None si rien de spécial."""
    out, perso = [], {}
    try:
        with zipfile.ZipFile(chemin) as z:
            for e in lire_zip(z, "xl/styles.xml").iter():
                if nu(e) == "numFmt":
                    perso[e.get("numFmtId")] = e.get("formatCode") or ""
                elif nu(e) == "cellXfs":
                    for x in e:
                        i, code = int(x.get("numFmtId") or 0), perso.get(x.get("numFmtId"), "")
                        nus = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code)
                        g = "date" if 14 <= i <= 17 or re.search(r"[dy]", nus, re.I) else "heure" if i in (18, 19, 20, 21) else \
                            "moment" if i == 22 else "%" if i in (9, 10) or "%" in nus else \
                            "$" if "$" in code else "€" if "€" in code else None
                        out.append(g)
            c1904 = b'date1904="1"' in z.read("xl/workbook.xml") or b'date1904="true"' in z.read("xl/workbook.xml")
    except (KeyError, ValueError, ET.ParseError):
        return [], False
    return out, c1904


def habiller(c, genre=None, c1904=False):
    """Une case comme un humain la lit."""
    if not c or c[1] in (None, ""):
        return "" if not c or not c[0] else "(formula)" if LANGUE == "en" else "(formule)"
    v = str(c[1])
    if c[2] == "b":
        return ("TRUE" if v == "1" else "FALSE") if LANGUE == "en" else "VRAI" if v == "1" else "FAUX"
    if c[2] in ("str", "e"):
        return v
    try:
        x = float(v)
    except ValueError:
        return v
    if genre in ("date", "moment") and 0 < x < 2958466:
        t = datetime(1904, 1, 1) if c1904 else datetime(1899, 12, 30)
        t += timedelta(days=x)
        return t.strftime("%Y-%m-%d" if genre == "date" and x == int(x) else "%Y-%m-%d %H:%M")
    if genre == "heure":
        m = round(x % 1 * 1440)
        return f"{m // 60 % 24:02}:{m % 60:02}"
    x, fin = (x * 100, " %") if genre == "%" else (x, f" {genre}" if genre in ("$", "€") else "")
    s = f"{x:.2f}" if genre in ("$", "€") and x != int(x) else f"{x:.10g}"
    ent, _, dec = s.partition(".")
    if LANGUE == "en":
        if "e" not in s and len(ent.lstrip("-")) > 4:
            ent = re.sub(r"(?<=\d)(?=(\d{3})+$)", ",", ent)
        n = ent + (f".{dec}" if dec else "")
        return n.replace("-", "-" + genre, 1) if genre in ("$", "€") and n[0] == "-" else genre + n if genre in ("$", "€") else n + fin.strip()
    if "e" not in s and len(ent.lstrip("-")) > 4:
        ent = re.sub(r"(?<=\d)(?=(\d{3})+$)", "\u202f", ent)
    return ent + (f",{dec}" if dec else "") + fin


class Classeur:
    def __init__(self, h):
        self.c = lire_classeur(objet(h))
        self.f, self.c1904 = formats_cases(objet(h))

    def voir(self, k):
        s = self.c["styles"].get(k)
        return habiller(self.c["cellules"].get(k), self.f[s] if s is not None and s < len(self.f) else None, self.c1904)


def etiquette(cl, feuille, ref):
    """Le nom d'une case tel qu'on le dirait : « Épicerie », « Loyer, mars »."""
    m = REF.fullmatch(ref)
    c, l, cases = col(m[1]), int(m[2]), cl.c["cellules"]
    def mot(k):
        x = cases.get(k)
        return court(x[1], 40) if x and x[2] == "str" and not x[0] and str(x[1]).strip() else None
    a = next((t for i in range(1, min(c, 60)) for t in [mot((feuille, f"{lettre(i)}{l}"))] if t), None)
    h = next((t for i in range(1, min(l, 30)) for t in [mot((feuille, f"{m[1]}{i}"))] if t), None)
    # l'en-tête n'aide que s'il y a plusieurs colonnes à distinguer
    if a and h:
        autres = {k[1] for k, x in cases.items() if k[0] == feuille and x[2] != "str" and k[1].endswith(str(l)) and REF.fullmatch(k[1])[2] == str(l)}
        h = h if len(autres) > 1 else None
    n = ", ".join(x for x in (a, h) if x)
    return f"« {n} »" if n else f"La case {ref}"


def phrase_case(A, B, k, x, y, note):
    if k[0] == "feuille":
        return f"La feuille « {k[1]} » a été " + ("ajoutée." if x == "(absente)" else "supprimée ou renommée." if y == "(absente)" else "masquée ou affichée.")
    if k[0] == "perdu":
        return f"Perdu dans le fichier : {k[1]} ({x} avant, {y} maintenant)."
    if k[0] == "nom défini":
        return f"Le nom de zone « {k[1]} » a changé."
    n = etiquette(A, *k)
    n = n if n.startswith("«") else etiquette(B, *k)
    ca, cb, u, v = A.c["cellules"].get(k), B.c["cellules"].get(k), A.voir(k), B.voir(k)
    fa, fb = ca and ca[0], cb and cb[0]
    if fa and cb and not fb:
        return f"{n} ne se calcule plus tout seul : la formule a été remplacée par {court(v, 40)}."
    if fa and not cb:
        return f"{n} : la formule a été effacée."
    if fb and not fa:
        return f"{n} se calcule maintenant tout seul" + (f" ({court(u, 30)} avant)." if u else ".")
    if fa and fb:
        return f"{n} : la formule a changé."
    if note:
        return f"{n} : le nombre {court(v, 30)} est devenu du texte, il ne comptera plus dans les totaux."
    if not u:
        return f"{n} : {court(v, 60)} ajouté."
    if not v:
        return f"{n} : {court(u, 60)} effacé."
    return f"{n} passe de {court(u, 60)} à {court(v, 60)}."


def lignes_decalees(A, B, f, nb):
    """Une ligne insérée décale tout : on aligne les lignes au lieu de montrer cent cases changées."""
    def lire(C):
        l = {}
        for (g, r), x in C.c["cellules"].items():
            if g == f:
                m = REF.fullmatch(r)
                l.setdefault(int(m[2]), {})[col(m[1])] = C.voir((g, r))
        fin = max(l, default=0)
        return None if fin > 4000 else [l.get(i, {}) for i in range(1, fin + 1)]
    la, lb = lire(A), lire(B)
    if la is None or lb is None:
        return None
    cle = lambda l: tuple(sorted(l.items()))
    ops = list(blocs([cle(x) for x in la], [cle(x) for x in lb]))
    bouge = [o for o in ops if o[0] in ("insert", "delete")]
    vrai = sum(sum(x.get(c) != y.get(c) for c in {*x, *y}) if op == "replace" and i2 - i1 == j2 - j1 else 0
               for op, i1, i2, j1, j2 in ops for x, y in [(la[i1] if i1 < len(la) else {}, lb[j1] if j1 < len(lb) else {})])
    vrai += sum(max(i2 - i1, j2 - j1) * 2 for op, i1, i2, j1, j2 in ops if op in ("insert", "delete") or i2 - i1 != j2 - j1)
    if not bouge or not any(i2 < len(la) and j2 < len(lb) for _, i1, i2, j1, j2 in bouge) or nb <= 2 * vrai:
        return None
    out, phrases = [], []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            for k in range(i2 - i1):
                if k < 1 or k >= i2 - i1 - 1:
                    out.append(["=", i1 + k + 1, j1 + k + 1, la[i1 + k], lb[j1 + k]])
                elif k == 1:
                    out.append(["...", i2 - i1 - 2])
            continue
        out += [["~" if op == "replace" else "-", i + 1, j1 + i - i1 + 1, la[i], lb[j1 + i - i1]] if i2 - i1 == j2 - j1
                else ["-", i + 1, None, la[i], {}] for i in range(i1, i2)]
        if i2 - i1 != j2 - j1:
            out += [["+", None, j + 1, {}, lb[j]] for j in range(j1, j2)]
        for n, l, q in ((i2 - i1, la[i1:i2], "supprimée"), (j2 - j1, lb[j1:j2], "ajoutée")):
            if n and i2 - i1 != j2 - j1:
                s = "s" if n > 1 else ""
                phrases.append(f"{n} ligne{s} {q}{s} : « {court(' · '.join(v for x in l[:3] for v in x.values() if v))} »")
    larg = min(8, max((c for x in out if x[0] != "..." for y in x[3:] for c in y), default=1))
    range_ = lambda l: [l.get(c, "") for c in range(1, larg + 1)]
    return {"nom": f, "colonnes": [lettre(c) for c in range(1, larg + 1)], "reste": max(0, len(out) - 80),
            "lignes": [x if x[0] == "..." else [*x[:3], range_(x[3]), range_(x[4])] for x in out[:80]]}, phrases


def vue_xlsx(a, b, c):
    A, B = Classeur(a), Classeur(b)
    C = B if c in (None, b) else Classeur(c)
    ecarts, parf = ecarts_xlsx(A.c, B.c), {}
    chg, feuilles, sauf = [], [], set()
    for e in ecarts:
        if e[0][0] in A.c["feuilles"] or e[0][0] in B.c["feuilles"]:
            if REF.fullmatch(e[0][1]):
                parf.setdefault(e[0][0], []).append(e)
    for f, es in parf.items():
        if f not in A.c["feuilles"] or f not in B.c["feuilles"]:
            sauf.add(f)                         # toute la feuille est neuve ou partie : une seule phrase suffit
            continue
        al = lignes_decalees(A, B, f, len(es)) if len(es) > 4 else None
        if al:
            sauf.add(f)
            feuilles.append(al[0])
            chg += [{"cle": None, "phrase": p, "etat": "fixe"} for p in al[1]]
            continue
        touche = {k[1] for k, *_ in es}
        pos = [(col(m[1]), int(m[2])) for m in map(REF.fullmatch, touche)]
        cs, ls = {1}, {1}
        for x, y in sorted(pos, key=lambda p: (p[1], p[0]))[:200]:
            cs |= {x - 1, x, x + 1} if len(cs) < 7 else set()
            ls |= {y - 1, y, y + 1} if len(ls) < 45 else set()
        cs, ls = sorted(x for x in cs if x > 0)[:8], sorted(y for y in ls if y > 0)[:45]
        ls = [y for y in ls if any(X.c["cellules"].get((f, f"{lettre(x)}{y}")) for X in (A, B) for x in cs)]
        cs = [x for x in cs if any(X.c["cellules"].get((f, f"{lettre(x)}{y}")) for X in (A, B) for y in ls)]
        lignes, prec = [], None
        for y in ls:
            if prec and y > prec + 1:
                lignes.append(["...", y - prec - 1])
            prec, rs = y, [f"{lettre(x)}{y}" for x in cs]
            lignes.append(["=", y, y, [A.voir((f, r)) for r in rs], [B.voir((f, r)) for r in rs], [r in touche for r in rs]])
        vus = {f"{lettre(x)}{y}" for x in cs for y in ls}
        feuilles.append({"nom": f, "colonnes": [lettre(x) for x in cs], "lignes": lignes, "reste": len(touche - vus)})
    for k, x, y, note in ecarts:
        if k[0] in sauf and REF.fullmatch(k[1]):
            continue
        case = k[0] in A.c["feuilles"] and REF.fullmatch(k[1])
        etat = "fixe"
        if case:
            m = [montrer(X.c["cellules"].get(k)) for X in (A, B, C)]
            etat = "ok" if m[2] == m[1] else "deja" if m[2] == m[0] else "conflit"
        chg.append({"cle": list(k), "phrase": phrase_case(A, B, k, x, y, note), "etat": etat})
    return {"genre": "xlsx", "feuilles": feuilles, "changements": chg}


def lire_souple(h):
    """Les lignes d'un texte, et vrai si on peut le réécrire sans rien abîmer."""
    try:
        return lire_lignes(objet(h)), True
    except UnicodeDecodeError:
        return Path(objet(h)).read_bytes().decode("cp1252", "replace").splitlines(True), False


def trouver_dans(y, c, j1, j2):
    """Où se trouve maintenant le passage y[j1:j2] dans c, ou None s'il a encore changé depuis."""
    if y == c:
        return j1, j2
    for op, p1, p2, q1, q2 in difflib.SequenceMatcher(None, y, c, autojunk=False).get_opcodes():
        if op == "equal" and p1 <= j1 and j2 <= p2:
            if j1 < j2 or p1 < j1 < p2 or (j1 == 0 and q1 == 0) or (j1 == len(y) and q2 == len(c)):
                return j1 - p1 + q1, j2 - p1 + q1
    return None


def vue_texte(nom, a, b, c):
    doc = genre_de(nom) == "docx"
    if doc:
        x, y = paragraphes(objet(a)), paragraphes(objet(b))
        z, sur = y if c in (None, b) else paragraphes(objet(c)), True
    else:
        (x, s1), (y, s2) = lire_souple(a), lire_souple(b)
        z, s3 = (y, True) if c in (None, b) else lire_souple(c)
        sur = s1 and s2 and s3
    vue, chg, ops = [], [], list(blocs(x, y))
    cour = lambda l: [t.rstrip("\r\n")[:3000] for t in l[:60]]
    for n, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == "equal":
            l = [t for t in cour(y[j1:j2]) if not doc or t.strip()] if j2 - j1 < 60 else None
            deb = [t.rstrip("\r\n")[:3000] for t in y[j1:j2] if not doc or t.strip()] if l is None else l
            avant = deb[-2:] if n < len(ops) - 1 else []
            apres = deb[:2] if n else []
            if len(apres) + len(avant) >= len(deb):
                vue += [{"t": "=", "x": t} for t in (deb if n and n < len(ops) - 1 else apres or avant)]
            else:
                vue += [{"t": "=", "x": t} for t in apres] + [{"t": "..."}] + [{"t": "=", "x": t} for t in avant]
            continue
        if len(chg) >= 200:
            chg.append({"cle": None, "phrase": "", "etat": "cache"})
            continue
        u, v = "".join(x[i1:i2]), "".join(y[j1:j2])
        seg = mots(u.rstrip("\r\n"), v.rstrip("\r\n")) if i2 - i1 == j2 - j1 == 1 else None
        etat = "fixe"
        if sur:
            m = trouver_dans(y, z, j1, j2)
            etat = "ok" if m else "deja" if trouver_dans(x, z, i1, i2) else "conflit"
        chg.append({"cle": [i1, i2], "etat": etat,
                    "phrase": phrase_texte(u, v, "paragraphe" if doc else "ligne") if max(i2 - i1, j2 - j1) == 1 else
                    " ".join(f"{k} {'paragraphe' if doc else 'ligne'}{'s' if k > 1 else ''} {q}{'s' if k > 1 else ''}."
                             for k, q in ((i2 - i1, "enlevé" if doc else "enlevée"), (j2 - j1, "ajouté" if doc else "ajoutée")) if k)})
        vue.append({"t": "chg", "n": len(chg) - 1, "seg": seg, "avant": cour(x[i1:i2]), "apres": cour(y[j1:j2]),
                    "coupe": max(i2 - i1, j2 - j1) > 60})
    return {"genre": "docx" if doc else "texte", "vue": vue, "changements": chg,
            "code": nom.lower().rsplit(".", 1)[-1] not in ("txt", "md", "docx", "rtf")}


def comparer(nom, a, b, c=None):
    """La vue avant/après d'un fichier. c = la version actuelle, pour savoir ce qui peut encore s'annuler."""
    ext = nom.lower().rsplit(".", 1)[-1]
    ta, tb = (objet(h).stat().st_size for h in (a, b))
    r = {"genre": "autre", "changements": [], "poids": [poids(ta), poids(tb)]}
    try:
        if ext in IMAGES:
            r["genre"] = "image"
            r["phrases"] = [f"L'image a changé ({poids(ta)} avant, {poids(tb)} maintenant)."]
            if max(ta, tb) <= 12_000_000:
                r["images"] = [f"data:image/{IMAGES[ext]};base64," + base64.b64encode(objet(h).read_bytes()).decode() for h in (a, b)]
            return r
        r.update(vue_xlsx(a, b, c) if ext in ("xlsx", "xlsm") else vue_texte(nom, a, b, c))
        r["phrases"] = [x["phrase"] for x in r["changements"] if x["phrase"]] or [
            "Aucune valeur n'a changé. La mise en forme, peut-être." if r["genre"] == "xlsx" else
            "Aucun mot n'a changé. La mise en forme, peut-être." if r["genre"] == "docx" else "Aucun texte n'a changé."]
    except (Erreur, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile, OSError):
        r.update(genre="autre", changements=[], phrases=[
            f"Le contenu a changé ({poids(ta)} avant, {poids(tb)} maintenant). Rembobine ne sait pas montrer ce type de fichier."])
    return r


# ---------------------------------------------------------------- annuler un seul changement

BALISE = re.compile(r'<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<(/?)(?:([\w.-]+):)?([\w.-]+)((?:[^<>"\']|"[^"]*"|\'[^\']*\')*?)(/?)>', re.S)


def places_p(xml):
    """Chaque paragraphe d'un Word : [début, fin, balise parente, paragraphe qui le contient]."""
    pile, out = [], []
    for m in BALISE.finditer(xml):
        if m[3] is None:
            continue
        if m[1]:
            nom, i = pile.pop()
            if nom != m[3]:
                raise Erreur("structure du document inconnue")
            if i is not None:
                out[i][1] = m.end()
            continue
        i = None
        if m[3] == "p":
            i = len(out)
            out.append([m.start(), m.end(), pile[-1][0] if pile else "", next((k for _, k in reversed(pile) if k is not None), None)])
        if not m[5]:
            pile.append((m[3], i))
    if pile:
        raise Erreur("structure du document inconnue")
    return out


def bloc_entier(pl, i1, i2):
    """Élargit au paragraphe qui contient une zone de texte, et à tout ce qu'il contient."""
    while pl[i1][3] is not None:
        i1 = pl[i1][3]
    fin = max(pl[k][1] for k in range(i1, i2))
    while i2 < len(pl) and pl[i2][0] < fin:
        i2 += 1
    return i1, i2


def relations(z):
    try:
        return {e.get("Id"): (e.get("Type"), e.get("Target"), e.get("TargetMode")) for e in lire_zip(z, "word/_rels/document.xml.rels")}
    except KeyError:
        return {}


def adapter(bout, za, zc, racine_a, racine_c):
    """Un morceau de l'ancien document, rendu valable dans le nouveau (images, liens, espaces de noms)."""
    if re.search(r"<\w+:(?:footnote|endnote|comment)Reference\b", bout):
        raise Erreur("ce passage contient une note ou un commentaire")
    ra, rc = relations(za), relations(zc)
    def lien(m):
        v = ra.get(m[2])
        if v is None:
            return m[0]
        def pareil_(w):
            if w != v:
                return False
            if v[2] == "External":
                return True
            p = "word/" + v[1].lstrip("/") if not v[1].startswith("/") else v[1][1:]
            return p in za.namelist() and p in zc.namelist() and za.read(p) == zc.read(p)
        n = m[2] if pareil_(rc.get(m[2])) else next((k for k, w in rc.items() if pareil_(w)), None)
        if n is None:
            raise Erreur("ce passage contient une image ou un lien qui n'est plus dans le document")
        return f'{m[1]}"{n}"'
    bout = re.sub(r'(\br:\w+=)"([^"]+)"', lien, bout)
    xa, xc = (dict(re.findall(r'xmlns:([\w.-]+)="([^"]*)"', r)) for r in (racine_a, racine_c))
    for p in sorted(set(re.findall(r"[<\s/]([\w.-]+):[\w.-]+", re.sub(r">[^<]*<", "><", bout))) - {"xml", "xmlns"}):
        if f'xmlns:{p}="' in bout or p not in xa:
            continue
        if p not in xc:
            bout = re.sub(r"^<[\w.:-]+", lambda m: f'{m[0]} xmlns:{p}="{xa[p]}"', bout, count=1)
        elif xa[p] != xc[p]:
            raise Erreur("les deux versions du document n'ont pas le même format")
    return bout


def defaire_docx(a, c, ops):
    """Dans le Word actuel c, remet les paragraphes i1:i2 de a à la place de j1:j2. Le reste ne bouge pas."""
    with zipfile.ZipFile(objet(a)) as za, zipfile.ZipFile(objet(c)) as zc:
        xa, xc = (z.read("word/document.xml").decode("utf-8") for z in (za, zc))
        pa, pc = places_p(xa), places_p(xc)
        ta, attendu = paragraphes(objet(a)), paragraphes(objet(c))
        ra, rc = (re.search(r"<[\w.]+:document\b[^>]*>", x)[0] for x in (xa, xc))
        if len(pa) != len(ta) or len(pc) != len(attendu):
            raise Erreur("structure du document inconnue")
        fait = len(pc) + 1
        for i1, i2, j1, j2 in sorted(ops, key=lambda o: o[2], reverse=True):
            if i1 < i2 and j1 < j2:
                (e1, e2), (f1, f2) = bloc_entier(pa, i1, i2), bloc_entier(pc, j1, j2)
                if i1 - e1 != j1 - f1:
                    raise Erreur("ce passage est dans une zone de texte qui a changé")
                i1, i2, j1, j2 = e1, e2, f1, f2
                if j2 > fait:
                    continue                    # déjà remis avec le paragraphe qui le contient
            haut_a = [k for k in range(i1, i2) if pa[k][3] is None or pa[k][3] < i1]
            haut_c = [k for k in range(j1, j2) if pc[k][3] is None or pc[k][3] < j1]
            neufs = [adapter(xa[pa[k][0]:pa[k][1]], za, zc, ra, rc) for k in haut_a]
            vieux = [xc[pc[k][0]:pc[k][1]] for k in haut_c]
            if any("sectPr" in t for t in neufs) != any("sectPr" in t for t in vieux):
                raise Erreur("ce passage contient un saut de section")
            commun = min(len(haut_a), len(haut_c))
            if len(haut_a) > commun:            # des paragraphes à ramener : seulement dans le texte courant
                if any(pa[k][2] != "body" for k in haut_a[commun:]):
                    raise Erreur("ce passage était dans un tableau")
                if commun:
                    if pc[haut_c[-1]][2] != "body":
                        raise Erreur("ce passage touche un tableau")
                    ou = pc[haut_c[-1]][1]
                elif j1 and pc[j1 - 1][2] == "body":
                    ou = pc[j1 - 1][1]
                elif j1 < len(pc) and pc[j1][2] == "body":
                    ou = pc[j1][0]
                else:
                    raise Erreur("ce passage touche un tableau")
                xc = xc[:ou] + "".join(neufs[commun:]) + xc[ou:]
            for n in reversed(range(len(haut_c))):
                d, f = pc[haut_c[n]][:2]
                xc = xc[:d] + (neufs[n] if n < commun else "") + xc[f:]
            attendu[j1:j2] = ta[i1:i2]
            fait = j1
        arbre = ET.fromstring(xc.encode("utf-8"))
        if any(nu(t) == "tc" and (not len(t) or nu(t[-1]) != "p") for t in arbre.iter()):
            raise Erreur("ce passage est dans un tableau")
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w") as s:
            for i in zc.infolist():
                s.writestr(i, xc.encode("utf-8") if i.filename == "word/document.xml" else zc.read(i.filename), compress_type=i.compress_type)
    if [texte(p) for p in arbre.iter() if nu(p) == "p"] != attendu:
        raise Erreur("le résultat ne correspond pas à ce qui était prévu")
    return tampon.getvalue()


def defaire(nom, a, b, c, cles):
    """Le fichier actuel c, sans les changements choisis entre a et b. Tout ce qui est venu après reste."""
    g, encore = genre_de(nom), "a encore changé depuis. Regarde l'onglet Versions."
    if g == "xlsx":
        A, B, C = (lire_classeur(objet(h)) for h in (a, b, c))
        ks = [tuple(k) for k in cles]
        for k in ks:
            if len(k) != 2 or not REF.fullmatch(str(k[1])) or k[0] not in A["feuilles"] or k[0] not in C["feuilles"]:
                raise Erreur("Ce changement ne s'annule pas seul. Annule le fichier au complet.")
            if montrer(B["cellules"].get(k)) != montrer(C["cellules"].get(k)):
                raise Erreur(f"La case {k[1]} {encore}")
        contenu = transplanter(c, a, ks)
        h = ranger(contenu)
        if {k for k, *_ in ecarts_xlsx(C, lire_classeur(objet(h)))} - set(ks):
            raise Erreur("Le résultat ne correspond pas à ce qui était prévu. Rien n'a été touché.")
        return h
    lire = (lambda h: paragraphes(objet(h))) if g == "docx" else (lambda h: lire_lignes(objet(h)))
    x, y, z = lire(a), lire(b), lire(c)
    choisis = {tuple(k) for k in cles}
    ops = [(i1, i2, *(trouver_dans(y, z, j1, j2) or (None, None))) for op, i1, i2, j1, j2 in blocs(x, y)
           if op != "equal" and (i1, i2) in choisis]
    if len(ops) != len(choisis):
        raise Erreur("Ce changement n'existe pas.")
    if any(o[2] is None for o in ops):
        raise Erreur(f"Ce passage {encore}")
    if g == "docx":
        try:
            return ranger(defaire_docx(a, c, ops))
        except Erreur as e:
            raise Erreur(f"Impossible d'annuler ce changement tout seul : {e}. Rien n'a été touché.")
    for i1, i2, j1, j2 in sorted(ops, key=lambda o: o[2], reverse=True):
        z[j1:j2] = x[i1:i2]
    # la dernière ligne d'un fichier n'a pas toujours de retour : on n'en colle pas deux ensemble
    fin = "\r\n" if any(l.endswith("\r\n") for l in z) else "\n"
    z = [l if l.endswith("\n") or k == len(z) - 1 else l + fin for k, l in enumerate(z)]
    return ranger("".join(z).encode("utf-8"))


def paire(db, q):
    """Le fichier demandé par la page : (dossier, chemin, avant, après, actuel, droits de la tâche)."""
    droits = None
    if q.get("repetition"):
        f = db.execute("SELECT f.*,r.dossier FROM rep_fichiers f JOIN repetitions r ON r.id=f.repetition WHERE f.repetition=? AND f.chemin=?", (int(q["repetition"]), str(q["fichier"]))).fetchone()
        if not f or not f["avant"] or not f["apres"]:
            raise Erreur("Ce fichier n'a pas d'avant et d'après à comparer.")
        return db.execute("SELECT * FROM dossiers WHERE id=?", (f["dossier"],)).fetchone(), f["chemin"], f["avant"], f["apres"], None, None
    if q.get("tache"):
        t, d = trouver_tache(db, int(q["tache"]))
        r = str(q["fichier"])
        cs = db.execute("SELECT * FROM changements WHERE dossier=? AND id>? AND id<=? AND chemin=? ORDER BY id",
                        (d["id"], t["depart"], t["jusqua"] or 1 << 60, r)).fetchall()
        a, b = (cs[0]["avant"], cs[-1]["apres"]) if cs else (None, None)
        rap = json.loads(t["rapport"] or "{}")
        droits = {json.dumps(e["cle"]): e["permis"] for x in ("bons", "mauvais") for e in rap.get(x, []) if e.get("fichier") == r and e["cle"]}
    elif q.get("session"):
        ids, r = sorted(int(x) for x in str(q["session"]).split(",")), str(q["fichier"])
        d = trouver_session(db, ids[0])[1]
        if any(trouver_session(db, i)[1]["id"] != d["id"] for i in ids):
            raise Erreur("Cette session vient d'un autre dossier.")
        l = [x for x in (resume_session(db, i).get(r) for i in ids) if x]
        a, b = (l[0][0], l[-1][1]) if l else (None, None)
    else:
        d, r = dossier_no(db, q), str(q["fichier"])
        a = etat_actuel(db, d).get(r)
        b = next((v["hash"] for v in versions(db, d, r) if v["numero"] == int(q["numero"])), None)
    if not a or not b:
        raise Erreur("Ce fichier n'a pas d'avant et d'après à comparer.")
    return d, r, a, b, etat_actuel(db, d).get(r), droits


def api_comparer(db, q):
    d, r, a, b, c, droits = paire(db, q)
    v = comparer(r, a, b, c or b)
    for x in v["changements"]:
        x["annulable"] = bool(q.get("numero") is None and c and x["etat"] == "ok")
        if droits is not None and x["cle"]:
            x["permis"] = droits.get(json.dumps(x["cle"]))
    v["changements"], v["total"] = v["changements"][:200], len(v["changements"])
    return {**v, "chemin": r, "present": bool(c)}


def api_defaire(db, q):
    d, r, *_ = paire(db, q)
    _, ill = examiner(db, d, complet=True, absent_ok=True)
    d, r, a, b, c, _ = paire(db, q)
    if not c:
        raise Erreur("Ce fichier n'existe plus. Récupère-le d'abord.")
    e = db.execute("SELECT mode FROM etat WHERE dossier=? AND chemin=?", (d["id"], r)).fetchone()
    h, messages = defaire(r, a, b, c, [q["cle"]]), []
    global dit
    vrai, dit = dit, lambda *x: messages.append(" ".join(map(str, x)))
    try:
        rate = restaurer(db, d, {r: (h, e["mode"] if e else None)}, f"un seul changement annulé : {r.rsplit('/', 1)[-1]}", ill)
    finally:
        dit = vrai
    return {"messages": messages[1:] if rate else ["C'est annulé. Le reste du fichier n'a pas bougé."], "attention": bool(rate)}


# ---------------------------------------------------------------- branchement pour les IA (MCP)

VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
CONSIGNES = ("Rembobine contrôle ce que tu changes vraiment dans les fichiers de l'utilisateur. AVANT de modifier un "
             "dossier surveillé, appelle commencer avec la demande de l'utilisateur mot pour mot et les permis les plus "
             "étroits possible. APRÈS, appelle verifier. Ne dis jamais que c'est fait avant d'avoir reçu VÉRIFIÉ. "
             "En cas de DÉPASSEMENT, appelle corriger puis revérifie, ou explique ce qui reste.")
PERMIS_AIDE = ("Ce que la demande autorise à changer, le plus étroit possible. Exemples : \"budget.xlsx#Budget!B2\", "
               "\"budget.xlsx#Budget!B2:B5\", \"notes.txt#L3-L5\", \"lettre.docx#P2\", \"rapport.txt\" (créer ou modifier), "
               "\"photos/*\", \"supprimer:vieux.txt\". Un renommage demande supprimer:ancien et nouveau.")
OUTILS = [
    {"name": "commencer", "title": "Commencer une tâche",
     "description": "À appeler avant de toucher aux fichiers. Note la demande et ce qui a le droit de changer. Renvoie le numéro de tâche.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["dossier", "demande", "permis"], "properties": {
         "dossier": {"type": "string", "description": "Chemin complet du dossier surveillé."},
         "demande": {"type": "string", "description": "La demande de l'utilisateur, mot pour mot."},
         "permis": {"type": "array", "minItems": 1, "items": {"type": "string"}, "description": PERMIS_AIDE},
         "repetition": {"type": "boolean", "description": "Vrai si l'utilisateur veut voir avant que ses fichiers changent : tu travailles alors sur une copie."}}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "verifier", "title": "Vérifier avant de dire que c'est fait",
     "description": "Compare ce qui a vraiment changé avec ce qui était permis : cellule par cellule pour Excel, ligne par ligne pour le texte. "
                    "À appeler avant de répondre à l'utilisateur.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["tache"], "properties": {
         "tache": {"type": "integer"},
         "permis": {"type": "array", "items": {"type": "string"},
                    "description": "Seulement si la tâche n'en a pas encore. " + PERMIS_AIDE}}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "corriger", "title": "Remettre ce qui dépasse",
     "description": "Remet seulement tes changements non permis et garde les permis. Annulable par l'utilisateur.",
     "inputSchema": {"type": "object", "additionalProperties": False, "required": ["tache"], "properties": {
         "tache": {"type": "integer"},
         "elements": {"type": "array", "items": {"type": "string"},
                      "description": "Identifiants donnés par verifier. Vide : tous les dépassements."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]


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


# ---------------------------------------------------------------- l'application Mac
#
# Fabriquée par le Mac lui-même (osacompile), donc sans avertissement de téléchargement.
# Le programme reste dans DEPOT : une mise à jour ne change pas l'application ni ses permissions.

ICONE = """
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
eRWARQC8Kj405GVAJgFQBw5LWAUY1go+gjpwUMIqQA4BsDtwSKg7AT8gbwj5AKcFDEZwAgieBmImMCiBMwCeFICZwGCEzgC4BEA7aBgCW0A8fYBjEsA9
UgMwZkgALDUA5oLDwPL8OWYBJTg7snc4CgC2CIBuQO+EdwAYa4ASHCDcKywFIGcEwKJArzB0gLgjwOgRU4He4JkAMEcATAZ7g/H5c80C0A7oEc7nzyrA
aIIs0APj4CXgcxhWA8+AAd3D+/yZBUAd0Dms8Z+xEfQOlgW6hfv5c0eA0WiB/SEdMuNZADiDtwZAT7Bb2Pp/H3QgAHYJdgVX/7/jCIC1wY5gWv+7pIsI
gIZAFzBP//jXAi5YYHGQmQ17+ce+FnAJtoiw0kn476IP8MEE80E2Zqzd3+6LwBM4UZyJLqr/jmuAIwgCHHT48++gFVwBQSCYzrJ/x0XgCUwHwuiq+O8n
BSAPBNJt9O94FvDBM+YDJGYdR//eBBhBAQK9PP4OloMtYELgRw/Bv88IcJgTrrFj0JHxurvGT5VuFoMsoBhwoafY33sEQBhwoc8ff49F4DlIBVZ6f/o9
FoEVBzaoByqMNz0m/jN6rQHOWEzWM0hwYjxbTzpa7m9lKAFKFpP1RrsF49lmuIc/WAq4YLGYPK83m9lsNh7riAnj8Xg8m23W6+fBfvcfDBkBrlksHu+e
xeKh5pMPhgwBRH0lfSHjQ8sQAAwGBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAO
BFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFAOBFDO/wEw9dxngF5B3AAA
AABJRU5ErkJggg=="""


def appli_mac():
    return Path.home() / "Applications/Rembobine.app"


def version_de(f):
    try:
        m = re.search(r"^VERSION = (\d+)$", f.read_text(encoding="utf-8"), re.M)
        return int(m[1]) if m else 0
    except OSError:
        return -1


def version_appli():
    try:
        return int(plistlib.loads((appli_mac() / "Contents/Info.plist").read_bytes()).get("CFBundleShortVersionString", 0))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return 0


def vivant(pid):
    if os.name == "nt":
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def relayer():
    """Double-clic : met à jour le Rembobine qui tourne. Renvoie vrai s'il n'y a plus rien à faire ici."""
    ici, fixe, j = Path(__file__).resolve(), DEPOT / "rembobine.py", deja_ouvert()
    avec_appli = sys.platform == "darwin" and version_appli() > 0
    if version_de(fixe) > VERSION:
        dit("Une version plus récente est déjà installée.")
        if avec_appli:
            subprocess.run(["/usr/bin/open", str(appli_mac())])
            return True
        if j:
            ouvrir_page(j)
        return bool(j)
    if j and int(j.get("version", 0)) == VERSION and ici.read_bytes() == fixe.read_bytes() and (not avec_appli or version_appli() >= APPLI):
        dit("Rembobine tourne déjà. Je rouvre sa page.")
        ouvrir_page(j)
        return True
    if not j and not avec_appli:
        return False
    if version_de(fixe) != VERSION or (avec_appli and version_appli() < APPLI):
        dit("Je mets Rembobine à jour...")
    installer_programme()
    if avec_appli and version_appli() < APPLI:
        # l'application d'abord : sinon elle relancerait l'ancienne surveillance
        subprocess.run(["/usr/bin/pkill", "-f", str(appli_mac() / "Contents/MacOS") + "/"], capture_output=True)
        time.sleep(1)
        fabriquer_appli()
    if j:
        try:
            os.kill(j["pid"], signal.SIGTERM)
        except OSError:
            pass
        for _ in range(60):
            if not vivant(j["pid"]):
                break
            time.sleep(.1)
    if avec_appli:
        subprocess.run(["/usr/bin/open", str(appli_mac())])
        dit("C'est fait. Tu peux fermer cette fenêtre.")
        return True
    return False


# ---------------------------------------------------------------- mise à jour depuis la page
#
# Rembobine ne contacte GitHub que quand on appuie sur le bouton, et n'envoie rien.

def telecharger(url, maxi):
    try:
        with urlopen(Request(url, headers={"User-Agent": "rembobine", "Accept": "application/vnd.github+json, */*"}), timeout=20) as r:
            b = r.read(maxi + 1)
    except OSError as e:
        curl = shutil.which("curl")             # certains Python de Mac n'ont pas les certificats
        x = subprocess.run([curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--max-time", "60", "-A", "rembobine", url], capture_output=True) if curl and url.startswith("https://") else None
        if not x or x.returncode:
            raise Erreur(f"GitHub ne répond pas : {e}")
        b = x.stdout
    if len(b) > maxi:
        raise Erreur("Le fichier reçu est trop gros. Je n'ai rien changé.")
    return b


API_GITHUB = "https://api.github.com/repos/"


def derniere_version():
    try:
        j = json.loads(telecharger(API_GITHUB + DEPOT_PUBLIC + "/releases/latest", 2_000_000))
        f = next(x for x in j["assets"] if x["name"] == "rembobine.py")
        return int(re.fullmatch(r"v?(\d+)", j["tag_name"])[1]), f["browser_download_url"], f["digest"]
    except (ValueError, KeyError, TypeError, StopIteration):
        raise Erreur("GitHub a répondu quelque chose d'inattendu. Je n'ai rien changé.")


def api_maj(db, q):
    if not DEPOT_PUBLIC:
        raise Erreur("Rembobine n'est pas encore publié : il n'y a pas d'endroit où chercher.")
    v, url, empreinte = derniere_version()
    if v <= VERSION:
        return {"messages": [f"Tu as déjà la dernière version ({VERSION})."]}
    if not q.get("installer"):
        return {"messages": [], "version": v}
    b = telecharger(url, 5_000_000)
    if not empreinte or not hmac.compare_digest("sha256:" + hashlib.sha256(b).hexdigest(), str(empreinte)):
        raise Erreur("Le fichier reçu n'est pas celui annoncé. Je n'ai rien changé.")
    tmp = DEPOT / "rembobine.nouveau"
    tmp.write_bytes(b)
    try:
        compile(b, "rembobine.py", "exec")
        if version_de(tmp) != v:
            raise ValueError
    except (SyntaxError, ValueError):
        tmp.unlink()
        raise Erreur("Le fichier reçu est abîmé. Je n'ai rien changé.")
    fixe = DEPOT / "rembobine.py"
    if fixe.exists():
        shutil.copyfile(fixe, DEPOT / "rembobine.avant.py")
    os.replace(tmp, fixe)
    threading.Thread(target=redemarrer, daemon=True).start()
    return {"messages": [f"Version {v} installée. Rembobine redémarre."]}


def redemarrer():
    """Remplace le programme en marche par la nouvelle version. La page ouverte garde sa clé."""
    time.sleep(.6)                              # le temps d'envoyer la réponse
    VERROU.acquire()                            # jamais au milieu d'une copie
    env = {**os.environ, "REMBOBINE_CLE": CLE, "REMBOBINE_PAR": ETAT_FENETRE.get("par", "terminal"), "REMBOBINE_DEPOT": str(DEPOT)}
    args = [sys.executable, str(DEPOT / "rembobine.py"), "fenetre", "--sans-navigateur", "--port", str(ETAT_FENETRE["port"])]
    if os.name == "nt":
        subprocess.Popen(args, env=env)
        os._exit(0)
    os.execve(sys.executable, args, env)


# ---------------------------------------------------------------- le résumé du jour

SOIR = 18                                       # l'heure du résumé


def bilan_du_jour(db):
    """Ce qui a bougé depuis minuit, tous dossiers confondus. Chaque fichier compte une fois."""
    minuit = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    f = {}
    for l in db.execute("SELECT c.dossier d, c.chemin n, c.avant a, c.apres b, s.genre g FROM changements c JOIN sessions s ON s.id=c.session "
                        "WHERE c.quand>=? AND s.genre<>'depart' ORDER BY c.id", (minuit,)):
        x = f.setdefault((l["d"], l["n"]), [l["a"], None, False])
        x[1], x[2] = l["b"], x[2] or l["g"] == "ia"
    v = [x for x in f.values() if x[0] != x[1]]
    return {"crees": sum(x[0] is None for x in v), "supprimes": sum(x[1] is None for x in v),
            "modifies": sum(x[0] is not None and x[1] is not None for x in v), "ia": sum(x[2] for x in v)}


def dire_bilan(b):
    en = LANGUE == "en"
    def nb(n, un, des):
        return f"{n} {un if n == 1 or (n == 0 and not en) else des}"
    m = [nb(b[k], *(e if en else f)) for k, f, e in (("modifies", ("modifié", "modifiés"), ("changed", "changed")),
                                                     ("crees", ("créé", "créés"), ("created", "created")), ("supprimes", ("supprimé", "supprimés"), ("deleted", "deleted"))) if b[k]]
    if not m:
        return "Today: nothing has changed" if en else "Aujourd'hui : rien n'a changé"
    return ("Today: " if en else "Aujourd'hui : ") + ", ".join(m) + (f" ({b['ia']} by an AI)" if en else f" ({b['ia']} par une IA)") * bool(b["ia"])


def noter_bilan(db):
    b = bilan_du_jour(db)
    STATUT["bilan"] = b
    t, f = dire_bilan(b), DEPOT / "resume.txt"
    if not f.exists() or f.read_text(encoding="utf-8") != t:
        f.write_text(t, encoding="utf-8")
    jour = datetime.now().strftime("%Y-%m-%d")
    if reglage(db, "soir") == "1" and datetime.now().hour >= SOIR and reglage(db, "soir_dit") != jour and not (DEPOT / "alerte.txt").exists():
        regler(db, "soir_dit", jour)
        if any(b.values()):
            prevenir(t)


def api_soir(db, q):
    regler(db, "soir", "1" if q.get("actif") else "0")
    return {"messages": [f"Résumé chaque jour à {SOIR} h." if q.get("actif") else "Résumé du soir arrêté."]}


def installer_programme():
    """Copie ce programme à sa place fixe, sauf si une version plus récente y est déjà."""
    ici, script = Path(__file__).resolve(), DEPOT / "rembobine.py"
    if ici != script and version_de(script) <= VERSION:
        tmp = script.with_suffix(".tmp")
        shutil.copyfile(ici, tmp)
        os.replace(tmp, script)
    return script


def entete_applet(barre):
    """L'icône en haut de l'écran. Elle passe par les outils d'Apple ; si le Mac la refuse, l'application marche sans."""
    if not barre:
        return "on poserIcone()\nend poserIcone\n\non retirerIcone()\nend retirerIcone\n\n"
    def a(x):
        return '"' + tr(x).replace("\\", "\\\\").replace('"', '\\"') + '"'
    lire = f"cat {shlex.quote(str(DEPOT / 'resume.txt'))} 2>/dev/null || true".replace("\\", "\\\\").replace('"', '\\"')
    return f"""use framework "Foundation"
use framework "AppKit"
use scripting additions

property laBarre : missing value
property leBilan : missing value

on poserIcone()
	try
		if laBarre is missing value then
			set laBarre to current application's NSStatusBar's systemStatusBar()'s statusItemWithLength:(-1.0)
			set lImage to current application's NSImage's imageWithSystemSymbolName:"arrow.counterclockwise.circle" accessibilityDescription:"Rembobine"
			if lImage is missing value then
				laBarre's button()'s setTitle:"R"
			else
				lImage's setTemplate:true
				laBarre's button()'s setImage:lImage
			end if
			set leMenu to current application's NSMenu's alloc()'s initWithTitle:"Rembobine"
			leMenu's setAutoenablesItems:false
			set leBilan to leMenu's addItemWithTitle:"Rembobine" action:(missing value) keyEquivalent:""
			leBilan's setEnabled:false
			leMenu's addItem:(current application's NSMenuItem's separatorItem())
			set lEntree to leMenu's addItemWithTitle:{a("Ouvrir Rembobine")} action:"ouvrirPage:" keyEquivalent:""
			lEntree's setTarget:me
			set lEntree to leMenu's addItemWithTitle:{a("Quitter (arrête la surveillance)")} action:"quitterTout:" keyEquivalent:""
			lEntree's setTarget:me
			laBarre's setMenu:leMenu
		end if
		set leTexte to do shell script "{lire}"
		if leTexte is not "" then leBilan's setTitle:leTexte
	end try
end poserIcone

on retirerIcone()
	try
		if laBarre is not missing value then current application's NSStatusBar's systemStatusBar()'s removeStatusItem:laBarre
	end try
	set laBarre to missing value
	set leBilan to missing value
end retirerIcone

on ouvrirPage:lEnvoyeur
	lancer("")
end ouvrirPage:

on quitterTout:lEnvoyeur
	tell me to quit
end quitterTout:

"""


def texte_applet(script, barre=True):
    def a(x):
        return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"'
    base = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
    env = f"REMBOBINE_DEPOT={shlex.quote(str(DEPOT))} "
    journal, alerte = shlex.quote(str(DEPOT / "application.log")), shlex.quote(str(DEPOT / "alerte.txt"))
    pid = shlex.quote(str(DEPOT / "fenetre.pid"))
    return entete_applet(barre) + f"""on lancer(leReste)
	do shell script {a(env + base + " appli")} & leReste & {a(f" >> {journal} 2>&1 &")}
end lancer

on run
	poserIcone()
	lancer("")
end run

on reopen
	lancer("")
end reopen

on idle
	poserIcone()
	try
		set leTexte to do shell script {a(f"if [ -s {alerte} ]; then cat {alerte}; rm -f {alerte}; fi")}
		if leTexte is not "" then display notification leTexte with title "Rembobine" sound name "Basso"
	end try
	try
		do shell script {a(f"kill -0 $(cat {pid})")}
	on error
		lancer(" --silencieux")
	end try
	return 10
end idle

on quit
	retirerIcone()
	try
		do shell script {a(env + base + " quitter")}
	end try
	continue quit
end quit
"""


def fabriquer_appli():
    if sys.platform != "darwin":
        raise Erreur("L'application est seulement pour Mac.")
    script, cible = installer_programme(), appli_mac()
    with tempfile.TemporaryDirectory() as t:
        src, app = Path(t) / "r.applescript", Path(t) / "Rembobine.app"
        for barre in (True, False):
            src.write_text(texte_applet(script, barre), encoding="utf-8")
            r = subprocess.run(["/usr/bin/osacompile", "-s", "-o", str(app), str(src)], capture_output=True, text=True)
            if not r.returncode:
                break
            print(f"icône en haut de l'écran : {r.stderr.strip()}", file=sys.stderr)
            shutil.rmtree(app, ignore_errors=True)
        if r.returncode:
            raise Erreur(f"Le Mac n'a pas pu fabriquer l'application : {r.stderr.strip()}")
        f = app / "Contents/Info.plist"
        infos = plistlib.loads(f.read_bytes())
        infos.pop("CFBundleIconName", None)
        pourquoi = tr("Rembobine garde une copie des fichiers que tu lui demandes de surveiller.")
        infos.update({"CFBundleIdentifier": "ca.rembobine.app", "CFBundleName": "Rembobine", "CFBundleDisplayName": "Rembobine",
                      "CFBundleShortVersionString": str(APPLI), "CFBundleIconFile": "applet",
                      **{f"NS{x}UsageDescription": pourquoi for x in
                         ("DesktopFolder", "DocumentsFolder", "DownloadsFolder", "RemovableVolumes", "NetworkVolumes")}})
        f.write_bytes(plistlib.dumps(infos))
        (app / "Contents/Resources/Assets.car").unlink() if (app / "Contents/Resources/Assets.car").exists() else None
        (app / "Contents/Resources/applet.icns").write_bytes(base64.b64decode(ICONE))
        r = subprocess.run(["/usr/bin/codesign", "--force", "--deep", "-s", "-", str(app)], capture_output=True, text=True)
        if r.returncode:
            raise Erreur(f"Signature locale refusée : {r.stderr.strip()}")
        cible.parent.mkdir(exist_ok=True)
        if cible.exists():
            infos = plistlib.loads((cible / "Contents/Info.plist").read_bytes())
            if infos.get("CFBundleIdentifier") != "ca.rembobine.app":
                raise Erreur(f"Une autre application porte déjà ce nom : {cible}")
            shutil.rmtree(cible)
        shutil.move(str(app), str(cible))
    if fichier_demarrage().exists():
        demarrage(True)
    return cible


def deja_ouvert():
    """L'adresse du Rembobine en marche, ou None."""
    try:
        j = json.loads((DEPOT / "fenetre.json").read_text())
        with urlopen(Request(f"http://127.0.0.1:{j['port']}/api/vivant", headers={"X-Cle": j["cle"]}), timeout=3) as r:
            if json.loads(r.read())["pid"] == j["pid"]:
                return j
    except (OSError, ValueError, KeyError):
        return None


def ouvrir_page(j):
    adresse = f"http://127.0.0.1:{j['port']}/#{j['cle']}"
    subprocess.run(["/usr/bin/open", adresse]) if sys.platform == "darwin" else webbrowser.open(adresse)


def cmd_appli(db, a):
    """Lancé par l'application : ouvre la page, et démarre la surveillance si elle ne tourne pas."""
    muet, verrou = DEPOT / "silencieux", DEPOT / "demarrage.verrou"
    silence = a.silencieux
    if muet.exists():
        silence = silence or time.time() - muet.stat().st_mtime < 120
        muet.unlink()
    j = deja_ouvert()
    if not j:
        try:
            if verrou.exists() and time.time() - verrou.stat().st_mtime > 15:
                verrou.unlink()
            os.close(os.open(verrou, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:                 # un autre lancement est en cours
            for _ in range(40):
                time.sleep(.25)
                j = deja_ouvert()
                if j:
                    break
        else:
            a.port, a.sans_navigateur, a.par = PORT, silence, "appli"
            return cmd_fenetre(db, a)
    if j and not silence:
        ouvrir_page(j)


def cmd_quitter(db, a):
    j = deja_ouvert()
    if j and j.get("par") == "appli":
        os.kill(j["pid"], signal.SIGTERM)


def cmd_application(db, a):
    dit(f"Application fabriquée : {fabriquer_appli()}")
    subprocess.run(["/usr/bin/open", str(appli_mac())])


def alerter(db, d, trouves):
    """Prévient quand beaucoup de fichiers disparaissent d'un coup (hors déplacements et retours)."""
    non = interdits(db, d["id"]) if trouves else ()
    if non and any(sous(x[0], non) for x in trouves) and db.execute(
            "SELECT genre FROM sessions WHERE id=(SELECT session FROM changements WHERE dossier=? ORDER BY id DESC LIMIT 1)", (d["id"],)).fetchone()["genre"] == "ia":
        return prevenir(tr(f"Une IA vient de changer un endroit intouchable dans {Path(d['chemin']).name}. Ouvre Rembobine pour le remettre."))
    if sum(1 for x in trouves if x[2] is None) < ALERTE:
        return
    c = db.execute("SELECT count(*) n, max(c.session) s FROM changements c JOIN sessions s ON s.id=c.session WHERE c.dossier=? "
                   "AND c.quand>? AND c.apres IS NULL AND c.deplace IS NULL AND s.genre<>'retour'", (d["id"], time.time() - 5)).fetchone()
    if c["n"] < ALERTE:
        return
    regler(db, "alerte", json.dumps({"session": c["s"], "dossier": d["id"], "n": c["n"], "quand": time.time()}))
    prevenir(tr(f"{c['n']} fichiers viennent de disparaître de {Path(d['chemin']).name}. Ouvre Rembobine pour les récupérer."))
    if sys.platform == "darwin" and not FENETRE_ALERTE.locked():
        threading.Thread(target=fenetre_alerte, args=(c["n"], Path(d["chemin"]).name), daemon=True).start()


# Une notification peut être coupée par un réglage du Mac. Cette petite fenêtre, non : elle sert seulement aux cas graves.
FENETRE_ALERTE = threading.Lock()
OSASCRIPT = "/usr/bin/osascript"
SCRIPT_ALERTE = """on run argv
	tell me to activate
	set r to display dialog (item 1 of argv) with title "Rembobine" buttons {item 2 of argv, item 3 of argv, item 4 of argv} default button 2 with icon caution giving up after 900
	return button returned of r
end run"""


def disparus(db, al):
    """Les fichiers de l'alerte qui manquent encore."""
    la = {l[0] for l in db.execute("SELECT chemin FROM etat WHERE dossier=?", (al["dossier"],))}
    return sorted({l[0] for l in db.execute("SELECT chemin FROM changements WHERE dossier=? AND session=? AND apres IS NULL AND deplace IS NULL AND avant IS NOT NULL",
                                            (al["dossier"], al["session"]))} - la)


def alerte_en_cours(db):
    al = json.loads(reglage(db, "alerte", "") or "null")
    l = disparus(db, al) if al else []
    d = db.execute("SELECT chemin FROM dossiers WHERE id=?", (al["dossier"],)).fetchone() if l else None
    return {**al, "n": len(l), "noms": [x.rsplit("/", 1)[-1] for x in l[:3]], "dans": d["chemin"]} if d else None


def api_alerte(db, q):
    al = json.loads(reglage(db, "alerte", "") or "null")
    regler(db, "alerte", "")
    if not q.get("recuperer"):
        return {"messages": ["C'est noté. Ils restent récupérables dans Fichiers supprimés."]}
    l = disparus(db, al) if al else []
    if not l:
        return {"messages": ["Rien à récupérer."]}
    return api_recuperer(db, {"dossier": al["dossier"], "chemins": l})


def fenetre_alerte(n, nom):
    if not FENETRE_ALERTE.acquire(blocking=False):
        return
    try:
        b = [tr("Plus tard"), tr("Voir"), tr("Récupérer")]
        x = subprocess.run([OSASCRIPT, "-e", SCRIPT_ALERTE, tr(f"{n} fichiers viennent de disparaître de {nom}.") + "\n\n" + tr("Si ce n'était pas voulu, tu peux les récupérer maintenant."), *b],
                           capture_output=True, text=True, timeout=1000)
        choix = x.stdout.strip()
        if x.returncode:
            print(f"fenetre d'alerte : {x.stderr.strip()}", file=sys.stderr, flush=True)
        if choix == b[1]:
            ouvrir_page(deja_ouvert() or ETAT_FENETRE)
        elif choix == b[2]:
            db = ouvrir()
            try:
                with VERROU:
                    m = api_alerte(db, {"recuperer": True})
            finally:
                db.close()
            subprocess.run([OSASCRIPT, "-e", 'on run argv', "-e", 'tell me to activate', "-e", 'display dialog (item 1 of argv) with title "Rembobine" buttons {"OK"} default button 1 giving up after 30', "-e", "end run",
                            "\n".join(tr(y) for y in m["messages"][-3:])], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError, Erreur) as e:
        print(f"fenetre d'alerte : {e}", file=sys.stderr, flush=True)
    finally:
        FENETRE_ALERTE.release()


def prevenir(message):
    (DEPOT / "alerte.txt").write_text(message, encoding="utf-8")
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        subprocess.run(["notify-send", "Rembobine", message], capture_output=True)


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


TEXTES_PAGE = {
    "Copies gardées après une panne : {0}": "Copies kept after a failure: {0}",
    "L'historique a été abîmé et ne les connaît plus. Rembobine peut les mettre dans un dossier, avec leur nom s'il se lit encore.": "The history was damaged and no longer knows them. Rembobine can put them in a folder, with their name if it can still be read.",
    "Les mettre dans un dossier": "Put them in a folder",
    "Type de fichier": "File type",
    "Documents": "Documents",
    "Tableaux": "Spreadsheets",
    "Images": "Pictures",
    "Audio et vidéo": "Audio and video",
    "Nom du fichier ou du dossier": "File or folder name",
    "Choisir ": "Choose ",
    "Choisir le dossier ": "Choose the folder ",
    "Directement ici": "Directly here",
    "fichier": "file",
    "autres": "other",
    "Afficher {0} de plus sur {1}": "Show {0} more of {1}",
    "Refermer": "Close list",
    "Choisir": "Choose",
    "Récupérer les {0}": "Recover all {0}",
    "Tout cocher": "Select all",
    "Aucun fichier supprimé ne correspond.": "No deleted file matches.",
    "{0} fichiers trouvés": "{0} files found",
    "{0} fichiers supprimés en {1} fois": "{0} files deleted, {1} separate times",
    "Voir plus ancien": "Show older",
    "Décocher": "Clear",
    "Récupérer la sélection": "Recover selection",
    "Résumé du soir": "Evening summary",
    "Une notification à 18 h, seulement si quelque chose a changé.": "A notification at 6 pm, only if something changed.",
    "Mise à jour": "Update",
    "Chercher": "Check",
    "Aujourd'hui, dans tous tes dossiers : ": "Today, in all your folders: ",
    ", dont {0} par une IA": ", {0} of them by an AI",
    "Aujourd'hui, rien n'a changé dans tes dossiers.": "Today, nothing has changed in your folders.",
    "Version {0}. ": "Version {0}. ",
    "Rembobine ne contacte GitHub que si tu appuies.": "Rembobine only contacts GitHub when you press the button.",
    "Pas encore publié : double-clique sur le nouveau fichier pour mettre à jour.": "Not published yet: double-click the new file to update.",
    "Ton application date d'une ancienne version. Ferme-la, puis refais-la.": "Your app is from an older version. Quit it, then rebuild it.",
    "Refaire Rembobine.app": "Rebuild Rembobine.app",
    "Je regarde sur GitHub...": "Checking GitHub...",
    "Installer la version {0} ?": "Install version {0}?",
    "Rembobine vérifie le fichier, puis redémarre tout seul. Ton historique ne bouge pas.": "Rembobine checks the file, then restarts by itself. Your history stays put.",
    "Installer": "Install",
    "{0} fichiers ont disparu de {1}, {2}.": "{0} files disappeared from {1}, {2}.",
    "Récupérer les fichiers disparus": "Recover the missing files",
    "C'était voulu": "It was on purpose",
    "Répétition": "Rehearsal",
    "Dans {0}, les IA travaillent sur une copie. Tu acceptes avant que tes fichiers changent.": "In {0}, AIs work on a copy. You accept before your files change.",
    "Dans {0}, les IA changent directement tes fichiers.": "In {0}, AIs change your files directly.",
    "À accepter": "To accept",
    "Une IA a travaillé sur une copie. Tes fichiers n'ont pas encore changé.": "An AI worked on a copy. Your files haven't changed yet.",
    "Accepter ": "Accept ",
    " depuis ": " from ",
    "Pas demandé": "Not requested",
    "En partie demandé": "Partly requested",
    "pas demandé": "not requested",
    "Ce que l'IA propose. Rien n'a encore changé.": "What the AI suggests. Nothing has changed yet.",
    "{0} fichiers de plus ne sont pas montrés et ne seront pas acceptés.": "{0} more files aren't shown and won't be accepted.",
    "Tout refuser": "Reject all",
    "Tout refuser ?": "Reject everything?",
    "Le travail de l'IA est jeté. Tes fichiers ne bougent pas.": "The AI's work is thrown away. Your files don't move.",
    "Tout accepter": "Accept all",
    "Accepter {0} sur {1}": "Accept {0} of {1}",
    "Une IA attend ton accord": "An AI is waiting for your approval",
    "Accepté": "Accepted",
    "Refusé": "Rejected",
    "En direct": "Live",
    "Intouchable pour les IA": "Off limits to AIs",
    "Claude Code et Codex sont arrêtés avant d'y toucher. Une autre IA branchée est signalée, et tu peux tout remettre.": "Claude Code and Codex are stopped before touching them. Any other connected AI is flagged, and you can put everything back.",
    "Permettre": "Allow",
    "Permettre aux IA de changer ": "Allow AIs to change ",
    "Permettre aux IA de changer « {0} » ?": "Allow AIs to change “{0}”?",
    "Elles pourront de nouveau le modifier si tu le demandes.": "They will be able to change it again if you ask.",
    "Aucun pour l'instant.": "None yet.",
    "Protéger un dossier": "Protect a folder",
    "Quel dossier les IA ne doivent-elles jamais changer ?": "Which folder must AIs never change?",
    "Protéger ce dossier": "Protect this folder",
    "Rembobine regarde ce dossier. Les changements arrivent ici.": "Rembobine is watching this folder. Changes show up here.",
    "Intouchable !": "Off limits!",
    "Rien n'a encore changé. Modifie un fichier pour voir.": "Nothing has changed yet. Edit a file to see.",
    "Une IA a touché un endroit intouchable": "An AI touched something off limits",
    "Mettre à jour": "Update",
    "Pour que les dossiers intouchables l'arrêtent avant qu'elle agisse": "So that protected folders stop it before it acts",
    "puis ": "then ",
    "remis comme à {0}": "put back as at {0}",
    ", puis ": ", then ",
    "remis": "put back",
    "récupéré": "recovered",
    "corrigé": "corrected",
    "{0} fichiers": "{0} files",
    "{0} fichiers reviennent comme avant.": "{0} files go back to how they were.",
    "\nLes fichiers que tu as retravaillés depuis ne bougent pas.": "\nFiles you have worked on since then stay as they are.",
    "en cours": "running",
    " et {0} de plus": " and {0} more",
    "et {0} de plus": "and {0} more",
    "Il n'en reste rien dans le dossier.": "Nothing is left of it in the folder.",
    "Le fichier est comme avant.": "The file is as it was before.",
    "Les fichiers sont comme avant.": "The files are as they were before.",
    "IA": "AI",
    "dans ": "in ",
    "Du début à la fin": "From start to finish",
    "Filtrer": "Filter",
    "Tout": "All",
    "Supprimés": "Deleted",
    "Par une IA": "By an AI",
    "Aucune IA n'a travaillé ici pour l'instant.": "No AI has worked here yet.",
    "Copie de départ faite {0}.": "First copy made {0}.",
    "Un instant...": "One moment...",
    "C'est fait.": "Done.",
    "modifié": "changed",
    "créé": "created",
    "déplacé": "moved",
    "supprimé": "deleted",
    "rien de changé": "nothing changed",
    "IA : ": "AI: ",
    "Aujourd'hui": "Today",
    "Hier": "Yesterday",
    "Copie de départ": "First copy",
    " dans ": " in ",
    "Reculer dans l'historique": "Go back in the history",
    "Avant ": "Before ",
    "Maintenant": "Now",
    "Juste avant ": "Just before ",
    "{0} étape{1} en arrière. Prochain changement : {2}": "{0} step{1} back. Next change: {2}",
    "Glisse vers la gauche pour reculer. Les traits vers le bas sont des suppressions.": "Drag left to go back. Marks pointing down are deletions.",
    "Rien n'a changé depuis la copie de départ.": "Nothing has changed since the first copy.",
    "Je regarde ce qui changerait...": "Checking what would change...",
    "Le dossier est déjà comme à ce moment-là.": "The folder is already as it was then.",
    "Tout le dossier": "The whole folder",
    "Seulement ": "Only ",
    "enlevé": "removed",
    "ramené": "brought back",
    "remis à une ancienne version": "set to an older version",
    "enlever": "remove",
    "ramener": "bring back",
    "rétablir": "restore",
    "et {0} autres": "and {0} more",
    "Rembobiner ?": "Rewind?",
    " Voici ce qui va bouger. Tu pourras annuler.": " Here is what will move. You can undo it.",
    "Rembobiner": "Rewind",
    "Retour juste avant {0}.": "Back to just before {0}.",
    "Retour {0}.": "Back to {0}.",
    "Choisis d'abord une date et une heure.": "Choose a date and time first.",
    " sous le nom ": " under the name ",
    "Version actuelle": "Current version",
    "Comparer": "Compare",
    "Comparer avec la version ": "Compare with version ",
    "Avant : le fichier actuel. Après : ce que tu aurais en remettant cette version.": "Before: the current file. After: what you would get by restoring this version.",
    "Remettre celle-ci": "Restore this one",
    "Remettre la version ": "Restore version ",
    "Une seule version connue.": "Only one known version.",
    "Après": "After",
    "Avant": "Before",
    "{0} ligne{1} sans changement": "{0} row{1} without changes",
    "Déjà remis": "Already put back",
    "A encore changé depuis": "Changed again since then",
    "Non permis": "Not permitted",
    "Permis": "Permitted",
    "Annuler ça": "Undo this",
    "Annuler : ": "Undo: ",
    "et {0} autres changements": "and {0} more changes",
    "{0} autre{1} endroit{2} de cette feuille ne sont pas dessinés ici.": "Other changed cells in this sheet not drawn here: {0}.",
    "Image après": "Picture after",
    "Image avant": "Picture before",
    "Passage sans changement": "Passage without changes",
    "La suite est trop longue pour être montrée ici.": "The rest is too long to show here.",
    "Seuls les 200 premiers changements sont montrés.": "Only the first 200 changes are shown.",
    "(vide)": "(empty)",
    "Écraser la version actuelle ?": "Overwrite the current version?",
    "Annuler ce changement ?": "Undo this change?",
    "\nCe fichier a changé après cette session. Ces changements partent aussi, mais ils restent dans l'historique.": "\nThis file changed after this session. Those changes go too, but they stay in the history.",
    "Écraser quand même": "Overwrite anyway",
    "Annuler ce changement": "Undo this change",
    ", et a encore changé depuis": ", and has changed again since",
    "Voir": "View",
    "Voir le changement de ": "View the change to ",
    "Ce qui a changé ": "What changed ",
    "Versions": "Versions",
    "Versions de ": "Versions of ",
    "Comme avant": "As before",
    "Remettre quand même": "Restore anyway",
    "Annuler": "Undo",
    "Annuler le changement de ": "Undo the change to ",
    "Tout annuler ?": "Undo everything?",
    ".\nLes fichiers que tu as retravaillés depuis ne bougent pas.": ".\nFiles you have worked on since then stay as they are.",
    "Tout annuler": "Undo all",
    " en cours": " running",
    "Beaucoup de suppressions": "Many deletions",
    "et {0} autre{1}": "and {0} more",
    "Fermer": "Close",
    "Détails": "Details",
    "Arrête d'abord l'IA": "Stop the AI first",
    "Lecture...": "Reading...",
    "et {0} autres fichiers": "and {0} more files",
    "Deuxième copie arrêtée": "Second copy stopped",
    "Aucune deuxième copie": "No second copy",
    "Aucune. Si ce disque lâche, les copies partent avec.": "None. If this disk fails, the copies go with it.",
    "Sur {0}, à jour {1}.": "On {0}, up to date {1}.",
    "Première copie sur {0}...": "First copy to {0}...",
    "Changer": "Change",
    "Choisir un disque": "Choose a disk",
    "Rembobine surveille dès l'ouverture de ta session, même sans cette fenêtre.": "Rembobine watches as soon as you log in, even without this window.",
    "Rien n'est surveillé tant que Rembobine est fermé.": "Nothing is watched while Rembobine is closed.",
    "Désactiver": "Turn off",
    "Activer": "Turn on",
    "{0} Mo de copies, {1} Go libres.": "{0} MB of copies, {1} GB free.",
    "Reprendre la surveillance": "Watch again",
    "Arrêter la surveillance": "Stop watching",
    " (arrêté)": " (stopped)",
    "Quel dossier veux-tu protéger ?": "Which folder do you want to protect?",
    "Tout ce qui y change pourra être annulé. Rien ne part sur internet.": "Anything that changes in it can be undone. Nothing goes to the internet.",
    "Choisir un dossier": "Choose a folder",
    "La surveillance est arrêtée pour ce dossier.": "Watching is stopped for this folder.",
    "Affichage": "View",
    "Historique": "History",
    "Contrôle des IA": "AI checks",
    "Fichiers supprimés": "Deleted files",
    "Vérifié": "Verified",
    "Dépassement": "Not permitted",
    "Non vérifié": "Not checked",
    "Rien changé": "No change",
    "Incomplet": "Incomplete",
    "Ce que l'IA a changé pendant cette tâche.": "What the AI changed during this task.",
    "Compris par l'IA : ": "As the AI understood it: ",
    "Avait le droit de changer : ": "Was allowed to change: ",
    "L'IA n'a pas dit ce qu'elle avait le droit de changer.": "The AI didn't say what it was allowed to change.",
    "{0} changement{1} non permis": "{0} change{1} not permitted",
    "Remettre ce qui dépasse": "Put back what wasn't permitted",
    "Remettre ce qui dépasse ?": "Put back what wasn't permitted?",
    "Les changements permis restent.\nSi tu as modifié ces fichiers toi-même pendant la tâche, ces changements-là partent aussi. Tu pourras annuler.": "Permitted changes stay.\nIf you changed these files yourself during the task, those changes go too. You can undo it.",
    "Remettre": "Put back",
    "Débrancher ": "Disconnect ",
    "Elle ne pourra plus faire vérifier son travail. Ton historique ne bouge pas.": "It will no longer be able to have its work checked. Your history stays as it is.",
    "Débrancher": "Disconnect",
    "Brancher ": "Connect ",
    "Brancher": "Connect",
    "Elle pourra faire vérifier ses changements dans tes dossiers surveillés, et remettre ceux qui dépassent ta demande.": "It will be able to have its changes checked in your watched folders, and put back those that go beyond your request.",
    "\nTes demandes dans ces dossiers seront notées ici, sur cet ordinateur seulement.": "\nYour requests in these folders will be written down here, on this computer only.",
    "\nElle verra ce qui a changé dans ces fichiers pendant sa tâche.": "\nIt will see what changed in these files during its task.",
    "  ✓ branchée": "  ✓ connected",
    "Une autre IA": "Another AI",
    "Aucune IA reconnue ici. Pour une autre :": "No known AI found here. For another one:",
    "Copier le réglage": "Copy the settings",
    "Copie refusée par le navigateur.": "The browser refused to copy.",
    "Claude (application)": "Claude (app)",
    "Aucune IA n'a encore fait vérifier son travail ici. Une fois branchée, elle déclare ce qu'elle a le droit de changer, et Rembobine compare avec la réalité.": "No AI has had its work checked here yet. Once connected, it says what it's allowed to change, and Rembobine compares that with what really happened.",
    "Nom du fichier": "File name",
    "Chercher un fichier": "Search for a file",
    "Voir les versions": "View versions",
    "Aucun fichier modifié ne porte ce nom.": "No changed file has this name.",
    "Aucun fichier n'a encore d'ancienne version.": "No file has an older version yet.",
    "et {0} autres. Cherche un nom.": "and {0} more. Search for a name.",
    "Chercher un fichier supprimé": "Search for a deleted file",
    "Aucun fichier supprimé ne porte ce nom.": "No deleted file has this name.",
    "Rien n'a été supprimé ici.": "Nothing has been deleted here.",
    "Récupérer les {0} fichiers": "Recover all {0} files",
    "Récupérer {0} fichiers ?": "Recover {0} files?",
    "Ils retournent exactement où ils étaient.": "They go back exactly where they were.",
    "Récupérer": "Recover",
    "Récupérer ": "Recover ",
    "et {0} autres. Cherche un nom pour les trouver.": "and {0} more. Search for a name to find them.",
    "La surveillance tourne tant que Rembobine est dans le Dock.": "Watching runs as long as Rembobine is in the Dock.",
    "Garde le Terminal ouvert : le fermer arrête la surveillance.": "Keep the Terminal open: closing it stops the watching.",
    "Rembobine est fermé.": "Rembobine is closed.",
    " Seule la surveillance automatique peut encore tourner.": " Only automatic watching may still be running.",
    " Plus rien n'est surveillé.": " Nothing is being watched any more.",
    "↑ Remonter": "↑ Go up",
    "Quel dossier surveiller ?": "Which folder should be watched?",
    "Surveiller ce dossier": "Watch this folder",
    "Où mettre la deuxième copie ?": "Where should the second copy go?",
    "La mettre ici": "Put it here",
    "Arrêter la deuxième copie ?": "Stop the second copy?",
    "Les prochains changements ne seront gardés que sur cet ordinateur.": "New changes will be kept on this computer only.",
    "Arrêter": "Stop",
    "Auto": "Auto",
    "Lagon": "Lagoon",
    "Grenade": "Pomegranate",
    "Fougère": "Fern",
    "Grand large": "Open sea",
    "Figue": "Fig",
    "Brume": "Mist",
    "Contraste": "Contrast",
    "Garder moins longtemps ?": "Keep for less time?",
    "Les versions de plus de {0} jours seront effacées pour toujours.": "Versions older than {0} days will be deleted for good.",
    "Effacer les vieilles versions": "Delete old versions",
    "Réglages": "Settings",
    "Dossiers surveillés": "Watched folders",
    "Ajouter un dossier": "Add a folder",
    "Rembobiner jusqu'ici": "Rewind to here",
    "Heure précise": "Exact time",
    "Date et heure": "Date and time",
    "Rembobiner à cette heure": "Rewind to this time",
    "Couleurs": "Colours",
    "Deuxième copie": "Second copy",
    "Application Mac": "Mac app",
    "Une icône, sans Terminal.": "An icon, no Terminal.",
    "Installer Rembobine.app": "Install Rembobine.app",
    "Tes IA": "Your AIs",
    "Au démarrage": "At startup",
    "Garder l'historique": "Keep the history",
    "7 jours": "7 days",
    "30 jours": "30 days",
    "90 jours": "90 days",
    "1 an": "1 year",
    "toujours": "forever",
    "Surveillance": "Watching",
    "Ne rien changer": "Change nothing",
    "Sous chaque version : ce qui changerait si tu la remets.": "Under each version: what would change if you restore it.",
    "Langue": "Language",
    "Comme mon ordinateur": "Same as my computer",
}

HTML = r"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Rembobine</title><link rel="icon" type="image/png" sizes="128x128" href="/icone.png"><link rel="apple-touch-icon" href="/icone.png"><style>
/* Polices Gabarito et Figtree, licence SIL OFL 1.1 (scripts.sil.org/OFL), réduites au français */
@font-face{font-family:Gab;font-weight:400 900;src:url(data:font/woff2;base64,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) format("woff2")}
@font-face{font-family:Fig;font-weight:300 900;src:url(data:font/woff2;base64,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) format("woff2")}
/* ciel = le dégradé de la page ; surciel = le texte posé dessus ; le reste vit dans les panneaux */
:root,[data-theme=auto],[data-theme=lagon]{color-scheme:light;--ciel:linear-gradient(168deg,#04283f 0,#07455c 28%,#0b6a75 52%,#12877f 72%,#54c3a6 90%,#b4ecd2 100%);--surciel:#fff;--fond:#07455c;
--panneau:#fff;--carte:#eef6f5;--encre:#0d2b36;--pale:#4b6670;--filet:#d5e4e4;--accent:#0b6a75;--suraccent:#fff;--rouge:#b3261e;--vert:#12694a}
[data-theme=grenade]{color-scheme:light;--ciel:linear-gradient(160deg,#3f0620 0,#7a0b35 28%,#ab1440 52%,#cf2f4e 74%,#f58a86 91%,#ffd0c4 100%);--surciel:#fff;--fond:#7a0b35;
--panneau:#fff;--carte:#fbf0f2;--encre:#36101f;--pale:#745260;--filet:#f0dbe0;--accent:#7a0b35;--suraccent:#fff;--rouge:#b3261e;--vert:#1b6b47}
[data-theme=fougere]{color-scheme:dark;--ciel:linear-gradient(172deg,#052019 0,#0a3d2b 28%,#14633f 52%,#2b8250 74%,#6fc489 92%,#b9ecc3 100%);--surciel:#fff;--fond:#0a3d2b;
--panneau:#12291f;--carte:#1b382b;--encre:#e6f4ea;--pale:#a3c2ae;--filet:#2b4b3b;--accent:#8fe0a8;--suraccent:#08251a;--rouge:#ffa396;--vert:#8fe0a8}
[data-theme=large]{color-scheme:dark;--ciel:linear-gradient(165deg,#08173d 0,#0f2f78 28%,#1a50ad 52%,#2a6fca 74%,#69b2ee 92%,#c0e6ff 100%);--surciel:#fff;--fond:#0f2f78;
--panneau:#142346;--carte:#1e3160;--encre:#e9f0ff;--pale:#a9bbe0;--filet:#2e4377;--accent:#8ecbff;--suraccent:#071a3c;--rouge:#ffa39c;--vert:#8be3b9}
[data-theme=figue]{color-scheme:dark;--ciel:linear-gradient(158deg,#260a20 0,#55143f 28%,#8a1f55 52%,#b83a62 74%,#ee8f8a 92%,#ffd3c2 100%);--surciel:#fff;--fond:#55143f;
--panneau:#2d1728;--carte:#402338;--encre:#fbeaf2;--pale:#d3adc0;--filet:#573349;--accent:#ffb0b4;--suraccent:#360d25;--rouge:#ffa396;--vert:#9fe0b0}
[data-theme=brume]{color-scheme:light;--ciel:linear-gradient(170deg,#86a9bb 0,#a5c1cf 30%,#c3d7e0 58%,#dde9ee 82%,#f3f8fa 100%);--surciel:#10222d;--fond:#c3d7e0;
--panneau:#fff;--carte:#f0f5f7;--encre:#10222d;--pale:#4c626f;--filet:#d8e3e9;--accent:#234c61;--suraccent:#fff;--rouge:#b3261e;--vert:#12694a}
[data-theme=contraste]{color-scheme:light;--ciel:linear-gradient(#fff,#fff);--surciel:#000;--fond:#fff;
--panneau:#fff;--carte:#fff;--encre:#000;--pale:#2b2b2b;--filet:#000;--accent:#0033a0;--suraccent:#fff;--rouge:#9b0000;--vert:#004d25}
@media(prefers-color-scheme:dark){[data-theme=auto]{color-scheme:dark;--ciel:linear-gradient(165deg,#08173d 0,#0f2f78 28%,#1a50ad 52%,#2a6fca 74%,#69b2ee 92%,#c0e6ff 100%);--fond:#0f2f78;
--panneau:#142346;--carte:#1e3160;--encre:#e9f0ff;--pale:#a9bbe0;--filet:#2e4377;--accent:#8ecbff;--suraccent:#071a3c;--rouge:#ffa39c;--vert:#8be3b9}}
*{box-sizing:border-box;min-width:0}html{background:var(--fond)}body{margin:0;min-height:100vh;color:var(--encre);font:16px/1.45 Fig,system-ui,sans-serif;-webkit-font-smoothing:antialiased}
/* reculer dans le temps fait remonter vers la partie sombre du ciel */
body::before{content:'';position:fixed;z-index:-1;inset:0 0 auto;height:max(100vh,900px);background:var(--ciel) 0 calc(var(--p,1)*100%)/100% 150% no-repeat;transition:background-position .35s}
button,input,select{font:inherit;color:inherit}button{cursor:pointer;border:0;background:none}h1,h2,h3,.vues,#pos,.plein{font-family:Gab,Fig,system-ui,sans-serif}
h1,h2,h3,p{margin:0;line-height:1.2}p{line-height:1.45}[hidden]{display:none!important}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}header :focus-visible{outline-color:var(--surciel)}button:disabled{cursor:default;opacity:.5}
.lien,.plein,header button,header summary{min-height:36px;padding:6px 14px;border-radius:18px;text-align:center;line-height:1.3}
.lien{background:var(--carte);color:var(--encre);font-weight:600;border:1px solid var(--filet)}.lien:hover:not(:disabled){border-color:var(--accent)}
.plein{background:var(--accent);color:var(--suraccent);font-weight:700;padding:8px 20px}.plein:hover{box-shadow:0 0 0 3px var(--filet)}.lien:active,.plein:active{transform:translateY(1px)}
.champ,select{border:1px solid var(--pale);background:var(--panneau);color:var(--encre);border-radius:12px;padding:8px 12px;min-height:40px;max-width:100%}
.pale{color:var(--pale)}.rouge{color:var(--rouge)}
header,.corps{max-width:1120px;margin:auto;padding-inline:clamp(12px,3vw,32px)}header{color:var(--surciel);padding-block:18px 26px}
.haut{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.marque{display:flex;align-items:center;gap:10px;margin-right:auto}h1{font-size:25px;font-weight:800;letter-spacing:-.4px}
#logo{width:58px;height:36px;display:block}.tourne g{animation:t .9s linear infinite reverse;transform-box:fill-box;transform-origin:center}@keyframes t{to{transform:rotate(360deg)}}
header button,header summary{color:var(--surciel);font-weight:600;border:1px solid color-mix(in srgb,var(--surciel) 45%,transparent);cursor:pointer}header button:hover,header summary:hover{border-color:var(--surciel)}
.rangee{display:flex;flex-wrap:wrap;gap:8px;flex-basis:100%;margin-top:8px}#dossiers{display:contents}#dossiers button{overflow-wrap:anywhere}#dossiers button[aria-current=true],header .plein{background:var(--surciel);color:var(--fond);border-color:var(--surciel);font-weight:700}#ajouter{border-style:dashed}
#alerte::before{content:'!';display:inline-block;width:18px;height:18px;line-height:18px;margin-right:7px;border-radius:50%;background:var(--surciel);color:var(--fond);font-size:13px;font-weight:800}
#k7{margin-top:22px}#pos{font-size:clamp(26px,4.6vw,40px);font-weight:700;line-height:1.1;letter-spacing:-.6px}#pos small{display:block;font:500 16px/1.4 Fig,system-ui,sans-serif;letter-spacing:0;margin-top:6px;overflow-wrap:anywhere}
.piste{position:relative;height:72px;margin-top:10px}.piste::before{content:'';position:absolute;inset:35px 0 auto;height:2px;border-radius:2px;background:var(--surciel)}
.piste i{position:absolute;bottom:37px;width:4px;margin-left:-2px;border-radius:3px 3px 0 0;background:var(--surciel);transition:opacity .2s}.piste i.mal{bottom:auto;top:37px;border-radius:0 0 3px 3px}.piste i.parti{opacity:.4}
#bande{appearance:none;-webkit-appearance:none;position:absolute;inset:0;width:100%;height:72px;margin:0;background:none;cursor:ew-resize;border-radius:12px;touch-action:pan-y}
#bande::-webkit-slider-thumb{-webkit-appearance:none;width:22px;height:46px;border-radius:11px;background:var(--surciel);border:4px solid var(--fond);box-shadow:0 0 0 2px var(--surciel)}
#bande::-moz-range-thumb{box-sizing:border-box;width:22px;height:46px;border-radius:11px;background:var(--surciel);border:4px solid var(--fond);box-shadow:0 0 0 2px var(--surciel)}
.tete{display:flex;flex-wrap:wrap;gap:10px 24px;align-items:end;justify-content:space-between}#pos{flex:1 1 300px}.ou{display:flex;flex-wrap:wrap;gap:10px;align-items:center}summary{list-style:none}summary::-webkit-details-marker{display:none}details[open]{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.corps{padding-bottom:48px}main{background:var(--panneau);border-radius:26px;padding:clamp(14px,2.6vw,28px);min-height:46vh}
[data-theme=contraste] main,[data-theme=contraste] dialog,[data-theme=contraste] .det,[data-theme=contraste] .vues{border:2px solid #000}[data-theme=auto].ech{background:linear-gradient(100deg,#0b6a75 50%,#0f2f78 50%)}
.vues{display:flex;flex-wrap:wrap;gap:4px;margin:0 0 20px;padding:4px;background:var(--carte);border-radius:22px;width:fit-content;max-width:100%}.vues button{min-height:36px;padding:6px 16px;border-radius:18px;font-weight:600;color:var(--pale)}.vues button[aria-pressed=true]{background:var(--accent);color:var(--suraccent)}.vues button:hover[aria-pressed=false]{color:var(--encre)}
.jour{font-size:21px;font-weight:700;padding:22px 0 6px}.jour:first-child{padding-top:0}
.ses,.fic{border-top:1px solid var(--filet)}.jour+.ses,.jour+.fic,.det .fic:first-child,#vl .fic:first-child{border-top:0}.ses{padding:13px 0}
.lig{display:grid;grid-template-columns:50px minmax(0,1fr) auto;gap:6px 12px;align-items:start}time{font-variant-numeric:tabular-nums;color:var(--pale);line-height:26px}.lig>.act,.lig>.sceau{align-self:center}
.fic .act{align-items:center}.filtres{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 18px}.filtres .lien{background:none}.filtres [aria-pressed=true]{background:var(--carte);border-color:var(--accent);box-shadow:inset 0 0 0 1px var(--accent)}
.his{position:relative;display:grid;grid-template-columns:50px minmax(0,1fr) auto;gap:4px 14px;align-items:center}.his>time{align-self:start}.tit{display:flex;flex-wrap:wrap;gap:2px 9px;align-items:baseline}.tit .ext{align-self:center;margin:0}
.ouvre{text-align:left;padding:0;font-size:17px;line-height:26px;overflow-wrap:anywhere}.ouvre::after{content:'';position:absolute;inset:-13px -12px;border-radius:14px}.ouvre:hover b{text-decoration:underline;text-underline-offset:3px}.ouvre:focus-visible{outline:0}.ouvre:focus-visible::after{outline:3px solid var(--accent);outline-offset:-3px}
.his .act{position:relative;z-index:1;justify-content:flex-end}.sous{display:flex;flex-wrap:wrap;gap:2px 18px;color:var(--pale);margin-top:2px;line-height:25px}.bref del,.bref ins{border-radius:5px;padding:1px 5px}.bref ins{text-decoration:none}.ia-t{align-self:center;border-radius:5px;background:var(--accent);color:var(--suraccent);font-weight:800;font-size:12px;line-height:18px;padding:0 7px}
.depuis{max-width:120px;font-size:14px;line-height:1.3;text-align:right}.fait{color:var(--vert);font-size:21px;font-weight:800;min-width:36px;text-align:center}.pas{font:700 16px/1.3 Gab,Fig,sans-serif;margin:0;padding:14px 0 2px;border-top:1px solid var(--filet)}.det>.pas:first-child{border-top:0;padding-top:8px}.pas+.fic{border-top:0}.debut{border-top:1px solid var(--filet);padding:16px 0 0}
.quoi{overflow-wrap:anywhere;line-height:26px}.qui{display:block}.resume{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center}.puces{display:flex;flex-wrap:wrap;gap:6px}
.puce{border-radius:13px;padding:0 11px;font-weight:600;font-size:15px;background:var(--carte);white-space:nowrap}.puce i{font-style:normal;font-weight:800}.puce.plusp{color:var(--vert)}.puce.moinsp{color:var(--rouge)}
.nomme{display:inline-flex;gap:8px;align-items:baseline;max-width:100%;overflow-wrap:anywhere}.ext{flex:none;align-self:flex-start;margin-top:4px;min-width:36px;padding:0 5px;border-radius:5px;background:#56616c;color:#fff;font:700 12px/18px Fig,system-ui,sans-serif;text-align:center}
.ext[data-t=tab]{background:#17754a}.ext[data-t=txt]{background:#235fc0}.ext[data-t=img]{background:#a92e78}.ext[data-t=pdf]{background:#b52d25}.ext[data-t=son]{background:#7a3fae}.ext[data-t=code]{background:#27606e}
.act{display:flex;flex-wrap:wrap;gap:8px}.det{margin:12px 0 4px;background:var(--carte);padding:4px 16px;border-radius:18px}.det .lien{background:var(--panneau)}
.fic{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px 14px;align-items:center;padding:10px 0;overflow-wrap:anywhere}.fic time{margin-right:8px}
pre{font:14px/1.55 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0 6px}.fic pre{grid-column:1/-1}pre .moins{color:var(--rouge);text-decoration:line-through}pre .plus{color:var(--vert);font-weight:700}
.ecart{padding:4px 0;overflow-wrap:anywhere}.cmd{background:var(--carte);padding:12px 16px;border-radius:14px;margin-bottom:16px}
.sceau{justify-self:start;border-radius:14px;padding:3px 13px;font-weight:700;white-space:nowrap;background:var(--carte);color:var(--vert)}.sceau.mal{background:var(--rouge);color:var(--panneau)}.sceau.pas{color:var(--pale);background:none;border:1px dashed var(--pale)}
dialog{border:0;border-radius:26px;background:var(--panneau);color:var(--encre);width:min(560px,calc(100vw - 20px));max-height:calc(100dvh - 20px);padding:clamp(16px,4vw,28px);overflow:auto}dialog::backdrop{background:var(--fond);opacity:.82}
dialog h2{font-size:25px;font-weight:700;margin-bottom:10px;overflow-wrap:anywhere}dialog p{overflow-wrap:anywhere}dialog .fin{display:flex;flex-wrap:wrap;gap:10px;justify-content:flex-end;margin-top:22px}
#vl{margin-top:10px}.apercu{max-height:230px;overflow:auto;margin-top:10px;padding:10px 14px;background:var(--carte);border-radius:14px;overflow-wrap:anywhere}#ou{margin:14px 0 10px}
#sous{height:min(280px,40vh);overflow:auto;margin-top:12px;background:var(--carte);border-radius:14px;padding:6px}#sous button{display:block;width:100%;text-align:left;padding:9px 12px;border-radius:10px;overflow-wrap:anywhere}#sous button:hover{background:var(--panneau)}
#themes{border:0;margin:0 0 8px;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(88px,1fr));gap:12px 10px}#themes label{position:relative;display:block;text-align:center;font-size:15px;font-weight:600;cursor:pointer}#themes input{position:absolute;opacity:0;inset:0;width:100%;height:60px;margin:0;cursor:pointer}
.ech{display:block;height:60px;border-radius:14px;background:var(--ciel);margin-bottom:5px;padding:26px 0 0 16px;overflow:hidden;box-shadow:inset 0 0 0 1px #7f8a9099}.ech i{display:block;height:40px;border-radius:8px 0 0;background:var(--panneau);box-shadow:0 0 0 1px #7f8a9099}
#themes input:checked+.ech{outline:3px solid var(--encre);outline-offset:2px}#themes input:focus-visible+.ech{outline:3px dashed var(--encre);outline-offset:4px}#themes label:has(:checked)::before{content:'✓';position:absolute;top:6px;left:8px;width:20px;height:20px;border-radius:50%;background:var(--panneau);color:var(--encre);font:800 13px/20px system-ui;z-index:1}
.reg{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 16px;align-items:center;padding:14px 0;border-top:1px solid var(--filet)}.reg.un{grid-template-columns:minmax(0,1fr)}.ia{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;justify-content:space-between;padding:6px 0}.ia b.oui{color:var(--vert)}main .ias{max-width:520px;margin-top:14px}#lec{width:min(1000px,calc(100vw - 20px))}.dit{margin:0;padding:0;list-style:none}.dit li{padding:2px 0;overflow-wrap:anywhere}.fic .dit{grid-column:1/-1;color:var(--encre)}
.chg{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;justify-content:space-between;padding:9px 0;border-top:1px solid var(--filet)}.chg:first-child{border-top:0}.chg p{flex:1 1 260px;overflow-wrap:anywhere}
.deux{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:8px 0 14px}.deux h4,.titre4{font:700 16px/1.3 Gab,Fig,sans-serif;margin:0 0 6px}.cadre{overflow:auto;border:1px solid var(--filet);border-radius:12px;max-height:52vh}.cadre img{display:block;max-width:100%;max-height:50vh;margin:auto}
.grille{border-collapse:collapse;width:100%;font-size:15px}.grille td,.grille th{border:1px solid var(--filet);padding:6px 10px;text-align:left;overflow-wrap:anywhere;min-width:64px;vertical-align:top}.grille tr:first-child th{border-top:0}.grille th{background:var(--carte);color:var(--pale);font-weight:600;font-size:13px;min-width:34px;width:34px;text-align:center}.grille .trou{text-align:center;color:var(--pale);background:var(--carte)}
.part{background:color-mix(in srgb,var(--rouge) 13%,var(--panneau));color:var(--rouge);font-weight:700}.arrive{background:color-mix(in srgb,var(--vert) 13%,var(--panneau));color:var(--vert);font-weight:700}
.feuille p{padding:5px 12px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere}.feuille{border:1px solid var(--filet);border-radius:14px;padding:10px 8px;margin-top:10px}.feuille.code p{font:14px/1.6 ui-monospace,Menlo,Consolas,monospace}.feuille del,.feuille ins{border-radius:5px;padding:1px 4px}.feuille ins{text-decoration:underline;text-underline-offset:3px}.feuille .bloc{margin:6px 0;padding:6px 0;background:var(--carte);border-radius:12px}.feuille .bloc .chg{padding:2px 12px;border:0}.feuille .trou{color:var(--pale);text-align:center}
@media(max-width:640px){.deux{grid-template-columns:minmax(0,1fr)}}
.rep{border:2px solid var(--accent);border-radius:20px;padding:16px 18px;margin-bottom:22px}.rep h3{font-size:21px;font-weight:700;margin:2px 0 10px;overflow-wrap:anywhere}.rep .fin{display:flex;flex-wrap:wrap;gap:10px;justify-content:flex-end;margin-top:16px}
.coche{display:flex;gap:11px;align-items:flex-start;cursor:pointer;min-height:28px;overflow-wrap:anywhere}.coche input{flex:none;width:21px;height:21px;margin:3px 0 0;accent-color:var(--accent)}.sousc{grid-column:1/-1;padding-left:32px;display:grid;gap:4px}.attend{display:flex;flex-wrap:wrap;gap:4px 14px;width:100%;text-align:left;background:var(--accent);color:var(--suraccent);border-radius:16px;padding:12px 18px;margin-bottom:16px;overflow-wrap:anywhere}
#perdus{display:flex;flex-wrap:wrap;gap:12px 20px;align-items:center;justify-content:space-between;background:#8f1d18;color:#fff;border-radius:18px;padding:14px 18px;margin-top:16px;overflow-wrap:anywhere}#perdus button{color:#fff;border-color:#ffffff99}#perdus .plein{background:#fff;color:#8f1d18;border-color:#fff}#perdus :focus-visible{outline-color:#fff}
#bilan{margin:10px 0 0;overflow-wrap:anywhere}
.evt .tit time{margin-right:2px}.choix{display:flex;gap:12px;align-items:center;min-height:40px;padding:4px 0;overflow-wrap:anywhere;cursor:pointer}.choix input{width:20px;height:20px;flex:none;accent-color:var(--accent)}.choix .nomme{min-width:0}.plie{text-align:left;min-height:36px;flex:1;min-width:0;overflow-wrap:anywhere}.plie::before{content:'';display:inline-block;border:5px solid transparent;border-left-color:currentColor;border-right:0;margin-right:10px}.plie[aria-expanded=true]::before{transform:rotate(90deg)}.creux{padding-left:32px}.barre{position:sticky;bottom:12px;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;background:var(--panneau);border:2px solid var(--accent);border-radius:18px;padding:12px 16px;margin-top:16px}.barre[hidden],.filtres[hidden]{display:none}@media(max-width:640px){.evt .fic{grid-template-columns:minmax(0,1fr)}.creux{padding-left:16px}}
.vif{display:flex;gap:10px;align-items:center;color:var(--pale);margin-bottom:12px}.vif i{width:11px;height:11px;border-radius:50%;background:var(--vert);animation:bat 1.6s infinite}.vif.arret i{background:var(--rouge);animation:none}@keyframes bat{50%{opacity:.25}}
.dl{display:grid;grid-template-columns:76px minmax(0,1fr);gap:4px 12px;padding:10px 12px;border-top:1px solid var(--filet)}.dl .mot{font-weight:700}.dl.c .mot{color:var(--vert)}.dl.s .mot{color:var(--rouge)}.dl.neuf{animation:arrive 1.4s ease-out}@keyframes arrive{0%{background:var(--carte);transform:translateY(-14px);opacity:0}25%{transform:none;opacity:1}100%{background:transparent}}
.reg h3{font-size:17px;font-weight:700}.reg .act{justify-content:flex-end}
#avis{position:fixed;z-index:9;left:50%;bottom:18px;transform:translateX(-50%);width:max-content;max-width:min(620px,calc(100vw - 24px));background:var(--encre);color:var(--panneau);padding:12px 20px;border-radius:20px;white-space:pre-line;font-weight:600;overflow-wrap:anywhere}#avis:empty{display:none}
@media(max-width:640px){.his{grid-template-columns:46px minmax(0,1fr)}.his .act{grid-column:2;justify-content:flex-start}.fait,.depuis{text-align:left;max-width:none}.vues{display:grid;grid-template-columns:1fr 1fr;width:auto}.lig{grid-template-columns:46px minmax(0,1fr)}.lig .act,.lig .sceau{grid-column:2;justify-self:start}.fic{grid-template-columns:minmax(0,1fr)}.reg{grid-template-columns:minmax(0,1fr)}.reg .act{justify-content:flex-start}main{border-radius:22px}}
@media(prefers-reduced-motion:reduce){*,*::before{animation:none!important;transition:none!important}}@media(prefers-contrast:more){.lien,.vues,.det{border:1px solid var(--encre)}}
</style></head><body><header><div class="haut"><div class="marque"><svg id="logo" viewBox="0 0 64 40" aria-hidden="true"><rect x="1.5" y="1.5" width="61" height="37" rx="9" fill="none" stroke="currentColor" stroke-width="3"/><g id="g"></g><g id="d"></g></svg><h1>Rembobine</h1></div>
<button id="alerte" hidden></button><button id="regler">Réglages</button><div class="rangee"><nav id="dossiers" aria-label="Dossiers surveillés"></nav><button id="ajouter">Ajouter un dossier</button></div></div>
<div id="perdus" role="alert" hidden></div>
<div id="k7" hidden><div class="tete"><p id="pos" aria-live="polite"></p><div class="ou"><button id="reculer" class="plein">Rembobiner jusqu'ici</button><details><summary>Heure précise</summary><input type="datetime-local" id="moment" class="champ" aria-label="Date et heure"><button id="revenir">Rembobiner à cette heure</button></details></div></div><div class="piste" id="piste"></div></div><p id="bilan" hidden></p></header>
<div class="corps"><main id="main"></main></div>
<dialog id="prot" aria-labelledby="rt"><h2 id="rt">Réglages</h2><fieldset id="themes" aria-label="Couleurs"></fieldset>
<div class="reg"><h3><label for="langue">Langue</label></h3><select id="langue"><option value="auto">Comme mon ordinateur</option><option value="fr" lang="fr">Français</option><option value="en" lang="en">English</option></select></div>
<div class="reg"><div><h3>Deuxième copie</h3><p id="dbl"></p></div><div class="act"><button id="dbch" class="lien"></button><button id="dbno" class="lien">Arrêter</button></div></div>
<div class="reg" id="app" hidden><div><h3>Application Mac</h3><p class="pale" id="apptx">Une icône, sans Terminal.</p></div><div class="act"><button id="appbt" class="lien">Installer Rembobine.app</button></div></div>
<div class="reg un"><h3>Tes IA</h3><div id="ias"></div></div>
<div class="reg"><div><h3>Répétition</h3><p class="pale" id="reptx"></p></div><div class="act"><button id="repbt" class="lien"></button></div></div>
<div class="reg un"><div><h3>Intouchable pour les IA</h3><p class="pale">Claude Code et Codex sont arrêtés avant d'y toucher. Une autre IA branchée est signalée, et tu peux tout remettre.</p></div><div id="non-ia"></div></div>
<div class="reg"><div><h3>Au démarrage</h3><p id="dem" class="pale"></p></div><div class="act"><button id="dembt" class="lien"></button></div></div>
<div class="reg"><div><h3><label for="jours">Garder l'historique</label></h3><p class="pale" id="esp"></p></div><select id="jours"><option value="7">7 jours</option><option value="30">30 jours</option><option value="90">90 jours</option><option value="365">1 an</option><option value="0">toujours</option></select></div>
<div class="reg"><div><h3>Surveillance</h3><p id="lieu" class="pale"></p><p class="pale" id="lien"></p></div><div class="act"><button id="pause" class="lien"></button></div></div>
<div class="reg"><div><h3>Résumé du soir</h3><p class="pale">Une notification à 18 h, seulement si quelque chose a changé.</p></div><div class="act"><button id="soirbt" class="lien"></button></div></div>
<div class="reg"><div><h3>Mise à jour</h3><p class="pale" id="majtx"></p></div><div class="act"><button id="majbt" class="lien">Chercher</button></div></div>
<div class="fin"><button id="rf" class="plein">Fermer</button></div></dialog>
<dialog id="conf"><h2 id="ct"></h2><p id="cp" style="white-space:pre-line"></p><div id="cx"></div><div class="fin"><button id="non" class="lien">Ne rien changer</button><button id="oui" class="plein"></button></div></dialog>
<dialog id="choix"><h2 id="cht"></h2><div class="act" id="disques" style="flex-wrap:wrap"></div><p class="pale" id="ici" style="overflow-wrap:anywhere"></p><div id="sous"></div><div class="fin"><button id="fermer" class="lien">Fermer</button><button id="prendre" class="plein"></button></div></dialog>
<dialog id="ver"><h2 id="vt"></h2><p class="pale" id="vp" style="overflow-wrap:anywhere"></p><p class="pale" id="vi">Sous chaque version : ce qui changerait si tu la remets.</p><div id="vl"></div><div class="fin"><button id="vf" class="lien">Fermer</button></div></dialog>
<dialog id="lec" aria-labelledby="lt"><h2 id="lt"></h2><p class="pale" id="lp"></p><div id="lv" style="margin-top:12px"></div><div class="fin"><button id="lver" class="lien">Versions</button><button id="lf" class="plein">Fermer</button></div></dialog>
<div id="avis" role="status"></div><script>{
const LANG=document.documentElement.lang,LOC=LANG+'-CA',EN={};
// les textes de Rembobine passent par T ; tes noms de fichiers, jamais
const T=(m,...v)=>{const k=typeof m==='string'?m:m.reduce((a,x,i)=>a+x+(i<v.length?`{${i}}`:''),''),t=EN[k]??k;return v.length?t.replace(/\{(\d)\}/g,(_,i)=>v[i]):t};
if(LANG!=='fr'){const w=document.createTreeWalker(document.body,4);let n;while(n=w.nextNode()){const t=n.data.trim();if(t&&!n.parentElement.closest('script'))n.data=n.data.replace(t,()=>T(t))}document.querySelectorAll('[aria-label]').forEach(e=>e.setAttribute('aria-label',T(e.getAttribute('aria-label'))))}
const cle=location.hash.slice(1),$=i=>document.getElementById(i);let etat=null,brut='',choisi=null,ouverte=null,fichiers=null,vue='temps',sup=null,filtre='',ici=null,occupe=false,timer,arret=null,glisse=false,but='ajouter';
// tout passe par textContent : un nom de fichier n'est jamais lu comme du code
const el=(t,o={},...k)=>{const e=document.createElement(t);for(const[a,v]of Object.entries(o))a==='on'?e.onclick=v:a in e&&a!=='style'?e[a]=v:e.setAttribute(a,v);e.append(...k.filter(x=>x!=null&&x!==false));return e};
async function api(nom,q,agir){const r=await fetch('/api/'+nom+(agir||!q?'':'?'+new URLSearchParams(q)),{method:agir?'POST':'GET',headers:{'X-Cle':cle},body:agir?JSON.stringify(q):undefined});const j=await r.json();if(!r.ok)throw new Error(j.erreur);return j}
const loger=()=>([...document.querySelectorAll('dialog[open]')].pop()||document.body).append($('avis'));document.querySelectorAll('dialog').forEach(d=>d.addEventListener('close',loger));
function avis(t){loger();$('avis').textContent=t;clearTimeout(timer);timer=setTimeout(()=>$('avis').textContent='',9000)}
async function agir(nom,q){if(occupe)return;occupe=true;$('logo').classList.add('tourne');avis(T('Un instant...'));try{const j=await api(nom,q,true);avis(j.messages.join('\n')||T('C\'est fait.'))}catch(e){avis(e.message)}occupe=false;$('logo').classList.remove('tourne');brut='';await rafraichir()}
function demander(titre,texte,bouton,garder){return new Promise(ok=>{if(!garder)$('cx').replaceChildren();$('ct').textContent=titre;$('cp').textContent=texte;$('oui').textContent=bouton;const d=$('conf');d.returnValue='';$('oui').onclick=()=>d.close('oui');$('non').onclick=()=>d.close();d.onclose=()=>ok(d.returnValue==='oui');d.showModal();$('non').focus()})}
const nomDe=c=>c.split(/[\\/]/).filter(Boolean).pop()||c,vide=s=>s.genre==='depart'||!Object.values(s.n).some(Boolean);
const nb=(n,k)=>LANG==='en'?`${n} ${T(k)}`:`${n} ${k}${n>1?'s':''}`;
const compte=n=>['modifié','créé','déplacé','supprimé'].filter(k=>n[k]).map(k=>nb(n[k],k)).join(', ')||T('rien de changé');
const date=t=>new Date(t*1000),hm=t=>date(t).toLocaleTimeString(LOC,{hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).replace(' h ',':');
const jour=t=>{const d=date(t),a=new Date(),h=new Date();h.setDate(h.getDate()-1);return d.toDateString()===a.toDateString()?T('Aujourd\'hui'):d.toDateString()===h.toDateString()?T('Hier'):d.toLocaleDateString(LOC,{weekday:'long',day:'numeric',month:'long'}).replace(/^./,c=>c.toUpperCase())};
const quand=t=>{const j=jour(t);return(["Aujourd'hui",T('Hier')].some(x=>x===j||EN[x]===j)?j.toLowerCase():LANG==='en'?'on '+j:'le '+j.toLowerCase())+(LANG==='en'?' at ':' à ')+hm(t)};
const TYPES={tab:'xlsx xls csv numbers ods tsv',txt:'docx doc pages odt txt md rtf',img:'png jpg jpeg heic gif webp svg psd ai tif tiff',pdf:'pdf',son:'mp4 mov mp3 wav m4a mkv avi',code:'py js ts html css json sh c cpp java go rs php sql yml yaml toml'};
const ext=c=>{const n=nomDe(c),x=/.\.([^.]{1,5})$/.exec(n)?.[1].toLowerCase()||'';return el('span',{className:'ext','data-t':Object.keys(TYPES).find(t=>TYPES[t].split(' ').includes(x))||'',ariaHidden:'true',textContent:x||'...'})};
const nomme=(c,pale)=>el('span',{className:'nomme'},ext(c),el('span',{},pale?c:el('b',{textContent:nomDe(c)}),!pale&&c.includes('/')?el('span',{className:'pale',textContent:T(' dans ')+c.slice(0,c.lastIndexOf('/'))}):''));
const dos=()=>etat?.dossiers.find(d=>d.id===choisi);
function bobine(id,plein){const x=id==='g'?20:44,r=6+7*Math.sqrt(plein);$(id).innerHTML=`<circle cx="${x}" cy="20" r="${r.toFixed(1)}" fill="currentColor" opacity=".38"/><circle cx="${x}" cy="20" r="6" fill="currentColor"/><path d="M${x-3} 20h6M${x} 17v6" stroke="var(--fond)" stroke-width="1.6"/>`}
function cassette(){const d=dos();$('k7').hidden=!d;if(!d)return;const l=d.sessions.filter(s=>!vide(s)).reverse(),n=l.length;let i=l.findIndex(s=>s.id===arret);if(i<0){i=n;arret=null}
 const b=el('input',{type:'range',id:'bande',min:0,max:n||1,step:1,value:n?i:1,disabled:!n,ariaLabel:T('Reculer dans l\'historique')});
 const dire=()=>{const v=n?+b.value:1,s=n?l[v]:null,p=n?v/n:1;arret=s?s.id:null;bobine('g',1-p*.85);bobine('d',.15+p*.85);document.documentElement.style.setProperty('--p',p);[...$('piste').querySelectorAll('i')].forEach((x,k)=>x.classList.toggle('parti',!!s&&k>=v));b.setAttribute('aria-valuetext',s?T('Avant ')+quand(s.debut):T('Maintenant'));
  $('pos').replaceChildren(s?T('Juste avant ')+quand(s.debut).replace(/^(aujourd'hui à|today at) /,''):T('Maintenant'),el('small',{textContent:s?T`${n-v} étape${n-v>1?'s':''} en arrière. Prochain changement : ${s.noms[0]||compte(s.n)}`:n?T('Glisse vers la gauche pour reculer. Les traits vers le bas sont des suppressions.'):T('Rien n\'a changé depuis la copie de départ.')}));$('reculer').hidden=!s};
 b.oninput=dire;b.onpointerdown=()=>glisse=true;b.onpointerup=b.onpointercancel=()=>glisse=false;
 const garde=document.activeElement?.id==='bande';$('piste').replaceChildren(...l.map((s,k)=>el('i',{className:s.genre!=='retour'&&s.n['supprimé']?'mal':'',style:`left:calc(11px + (100% - 22px)*${k/n});height:${Math.round(7+Math.min(1,Math.log10(1+Object.values(s.n).reduce((a,b)=>a+b,0))/2)*21)}px`})),b);dire();if(garde)b.focus()}
async function rembobiner(quoi,texte){const d=dos();let l;avis(T('Je regarde ce qui changerait...'));try{l=(await api('apercu',{dossier:d.id,...quoi})).fichiers}catch(e){return avis(e.message)}$('avis').textContent='';
 if(!l.length)return avis(T('Le dossier est déjà comme à ce moment-là.'));
 const parts=[...new Set(l.map(f=>f.chemin.includes('/')?f.chemin.split('/')[0]:null).filter(Boolean))].sort(),sel=el('select',{id:'ou'},el('option',{value:'',textContent:T('Tout le dossier')}),...parts.map(p=>el('option',{value:p,textContent:T('Seulement ')+p}))),liste=el('div',{className:'apercu'}),n=el('p',{});
 const montrer=()=>{const v=l.filter(f=>!sel.value||f.chemin.startsWith(sel.value+'/')),c=a=>v.filter(f=>f.action===a).length;n.replaceChildren(el('b',{textContent:[['enlever',T('enlevé')],['ramener',T('ramené')],['rétablir',T('remis à une ancienne version')]].filter(([a])=>c(a)).map(([a,t])=>`${c(a)} ${t}`).join(', ')}));
  liste.replaceChildren(...v.slice(0,200).map(f=>el('div',{},el('span',{className:f.action==='enlever'?'rouge':'pale',textContent:T(f.action)+' '}),f.chemin)),v.length>200?el('div',{className:'pale',textContent:T`et ${v.length-200} autres`}):'')};
 sel.onchange=montrer;montrer();$('cx').replaceChildren(...(parts.length?[sel]:[]),n,liste);
 if(await demander(T('Rembobiner ?'),texte+T(' Voici ce qui va bouger. Tu pourras annuler.'),T('Rembobiner'),true)){arret=null;agir('avant',{dossier:d.id,...quoi,seulement:sel.value})}}
$('reculer').onclick=()=>{const s=dos().sessions.find(x=>x.id===arret);if(s)rembobiner({session:s.id},T`Retour juste avant ${quand(s.debut)}.`)};
$('revenir').onclick=()=>{const m=$('moment').value;if(!m)return avis(T('Choisis d\'abord une date et une heure.'));rembobiner({moment:m},T`Retour ${quand(new Date(m)/1000)}.`)};
async function voirVersions(chemin){const d=dos();try{const j=await api('versions',{dossier:d.id,chemin});$('vt').textContent=nomDe(chemin);$('vp').textContent=chemin;
 $('vl').replaceChildren(...(j.versions.length?j.versions.map(v=>el('div',{className:'fic'},el('div',{},el('b',{textContent:v.depart?T('Copie de départ'):quand(v.quand).replace(/^./,c=>c.toUpperCase())}),v.nom!==chemin?el('span',{className:'pale',textContent:T(' sous le nom ')+nomDe(v.nom)}):''),
  v.actuelle?el('span',{className:'pale',textContent:T('Version actuelle')}):el('div',{className:'act'},j.existe?el('button',{className:'lien',textContent:T('Comparer'),ariaLabel:T('Comparer avec la version ')+v.numero,on:()=>voirChangement({dossier:d.id,fichier:chemin,numero:v.numero},T('Avant : le fichier actuel. Après : ce que tu aurais en remettant cette version.'))}):'',el('button',{className:'lien',textContent:T('Remettre celle-ci'),ariaLabel:T('Remettre la version ')+v.numero,on:()=>{$('ver').close();agir('version',{dossier:d.id,chemin,numero:v.numero,hash:v.hash})}})),v.ecarts.length?dit(v.ecarts):'')):[el('p',{textContent:T('Une seule version connue.')})]));
 if(!$('ver').open)$('ver').showModal()}catch(e){avis(e.message)}}
$('vf').onclick=()=>$('ver').close();
const dit=l=>el('ul',{className:'dit'},...l.map(t=>el('li',{textContent:t})));
const signe=(k,t)=>el(k==='-'?'del':'ins',{className:k==='-'?'part':'arrive',textContent:t});
function grille(f,quel,seul){const n=f.colonnes.length;return el('div',{className:'cadre',tabIndex:0,role:'region',ariaLabel:quel?T('Après'):T('Avant')},el('table',{className:'grille'},el('tr',{},el('th',{textContent:''}),...f.colonnes.map(c=>el('th',{textContent:c}))),
 ...f.lignes.map(l=>{if(l[0]==='...')return el('tr',{},el('td',{className:'trou',colSpan:n+1,textContent:T`${l[1]} ligne${l[1]>1?'s':''} sans changement`}));
  const c=l[3+quel],autre=l[4-quel],vide=l[1+quel]===null;return el('tr',{},el('th',{textContent:vide?'':l[1+quel]}),...c.map((t,k)=>{const x=l[5]?l[5][k]:l[0]!=='='&&(l[0]!=='~'||t!==autre[k]);return el('td',{className:x&&(t||l[5])?(quel?'arrive':'part'):'',textContent:x&&(t||l[5])?(quel?'+ ':'− ')+(t||T('(vide)')):t})}))})))}
let vueQ=null;
async function voirChangement(q,titre2){vueQ=[q,titre2];let v;try{v=await api('comparer',q)}catch(e){return avis(e.message)}
 $('lt').textContent=nomDe(v.chemin);$('lver').onclick=()=>{$('lec').close();voirVersions(v.chemin)};$('lver').hidden=!q.session;$('lp').textContent=titre2;
 const etats={deja:T('Déjà remis'),conflit:T('A encore changé depuis')},defaire=(x,n)=>el('div',{className:'act',style:'align-items:center'},x.permis===false?el('span',{className:'sceau mal',textContent:T('Non permis')}):x.permis?el('span',{className:'sceau',textContent:T('Permis')}):'',x.annulable?el('button',{className:'lien',textContent:T('Annuler ça'),ariaLabel:T('Annuler : ')+x.phrase,on:async()=>{await agir('defaire',{...q,cle:x.cle});if($('lec').open)voirChangement(...vueQ)}}):etats[x.etat]&&!('numero' in q)&&!q.repetition?el('span',{className:'pale',textContent:etats[x.etat]}):'');
 const c=v.changements,liste=()=>el('div',{},...(c.length?c.slice(0,40).filter(x=>x.phrase).map(x=>el('div',{className:'chg'},el('p',{textContent:x.phrase}),defaire(x))):[dit(v.phrases)]),v.total>40?el('p',{className:'pale',textContent:T`et ${v.total-40} autres changements`}):'');
 const deux=(a,b)=>el('div',{className:'deux'},el('div',{},el('h4',{textContent:T('Avant')}),a),el('div',{},el('h4',{textContent:T('Après')}),b));
 let k=[];
 if(v.genre==='xlsx')k=[liste(),...v.feuilles.flatMap(f=>[v.feuilles.length>1?el('h3',{textContent:f.nom,style:'margin:12px 0 2px'}):'',deux(grille(f,0),grille(f,1)),f.reste?el('p',{className:'pale',textContent:T`${f.reste} autre${f.reste>1?'s':''} endroit${f.reste>1?'s':''} de cette feuille ne sont pas dessinés ici.`}):''])];
 else if(v.genre==='image')k=[dit(v.phrases),v.images?deux(...v.images.map((u,n)=>el('div',{className:'cadre'},el('img',{src:u,alt:n?T('Image après'):T('Image avant')})))):''];
 else if(v.vue&&c.length)k=[el('div',{className:'feuille'+(v.code?' code':'')},...v.vue.map(x=>{if(x.t==='=')return el('p',{textContent:x.x||' '});if(x.t==='...')return el('p',{className:'trou',textContent:'· · ·',ariaLabel:T('Passage sans changement')});
  const z=c[x.n],corps=x.seg?[el('p',{},...x.seg.map(([s,t])=>s==='='?t:signe(s,t)))]:[...x.avant.map(t=>el('p',{},signe('-',t||' '))),...x.apres.map(t=>el('p',{},signe('+',t||' ')))];
  return el('div',{className:'bloc'},...corps,x.coupe?el('p',{className:'pale',textContent:T('La suite est trop longue pour être montrée ici.')}):'',el('div',{className:'chg'},x.seg||x.avant.length+x.apres.length<3?el('span'):el('p',{className:'pale',textContent:z.phrase}),defaire(z)))})),v.total>200?el('p',{className:'pale',textContent:T('Seuls les 200 premiers changements sont montrés.')}):''];
 else k=[dit(v.phrases)];
 $('lv').replaceChildren(...k);if(!$('lec').open){$('lec').showModal();$('lec').scrollTop=0}}
$('lf').onclick=()=>$('lec').close();
function ligneFichier(s,f){const c=f.etat==='conflit';
 const remettre=async()=>{if(await demander(c?T('Écraser la version actuelle ?'):T('Annuler ce changement ?'),f.chemin+(c?T('\nCe fichier a changé après cette session. Ces changements partent aussi, mais ils restent dans l\'historique.'):''),c?T('Écraser quand même'):T('Annuler ce changement')))agir('annuler',{session:s.id,fichier:f.chemin,forcer:c})};
 return el('div',{className:'fic'},el('div',{},nomme(f.chemin),' ',el('span',{className:f.verbe==='supprimé'?'rouge':'pale',textContent:f.verbe_dit+(c?T(', et a encore changé depuis'):'')})),
 el('div',{className:'act'},f.compare?el('button',{className:'lien',textContent:T('Voir'),ariaLabel:T('Voir le changement de ')+f.chemin,on:()=>voirChangement({session:s.id,fichier:f.chemin},T('Ce qui a changé ')+quand(s.debut)+'.')}):'',el('button',{className:'lien',textContent:T('Versions'),ariaLabel:T('Versions de ')+f.chemin,on:()=>voirVersions(f.chemin)}),f.etat==='deja'?el('span',{className:'pale',textContent:T('Comme avant')}):s.active?'':el('button',{className:'lien',textContent:c?T('Remettre quand même'):T('Annuler'),on:remettre,ariaLabel:T('Annuler le changement de ')+f.chemin})),f.phrases.length?dit(f.phrases):null)}
const accord=(v,n)=>LANG==='en'?T(v):v+(n>1&&!/s$/.test(v)?'s':'');
const etape=(e,n)=>!e.quoi?compte(e.n):e.heure?T`remis comme à ${e.heure}`:accord(e.quoi,n);
function recit(h){let l=h.etapes.map(e=>etape(e,h.total)).filter((x,k,t)=>x!==t[k-1]);if(l.length>4)return l[0]+', '+l[1]+' … '+T('puis ')+l[l.length-1];return l.length<2?l.join(''):l.slice(0,-1).join(', ')+T(', puis ')+l[l.length-1]}
let filtreH='tout';
function ligneHistoire(h){const o=ouverte===h.cle,un=h.total===1,direct=h.vue&&h.etapes.length===1&&!h.ia,nom=un?nomDe(h.noms[0]):T`${h.total} fichiers`;
 const annuler=async()=>{if(un||await demander(T('Tout annuler ?'),T`${h.total} fichiers reviennent comme avant.`+T('\nLes fichiers que tu as retravaillés depuis ne bougent pas.'),T('Tout annuler')))agir('annuler_histoire',{cle:h.cle})};
 const voir=()=>voirChangement({session:h.cle,fichier:h.noms[0]},T('Ce qui a changé ')+quand(h.etapes[0].debut)+'.');
 const quoi=h.total?recit(h):T('rien de changé'),bout=h.active?el('span',{className:'pale',textContent:T('en cours')}):h.recup?.length?el('button',{className:'lien',textContent:T('Récupérer'),ariaLabel:T('Récupérer ')+nom,on:()=>agir('recuperer',{dossier:choisi,chemins:h.recup})}):h.revenu||h.pareil?el('span',{className:'fait',textContent:'✓',title:T('Comme avant'),role:'img',ariaLabel:T('Comme avant')}):h.annulable?el('button',{className:'lien',textContent:h.parti?T('Récupérer'):un?T('Annuler'):T('Tout annuler'),ariaLabel:(h.parti?T('Récupérer '):T('Annuler : '))+nom,on:annuler}):h.total?el('span',{className:'pale depuis',textContent:T('A encore changé depuis')}):'';
 const sous=[];if(h.interdit)sous.push(el('b',{className:'rouge',textContent:T('Une IA a touché un endroit intouchable')}));if(h.alerte)sous.push(el('b',{className:'rouge',textContent:T('Beaucoup de suppressions')}));
 if(!un&&h.total)sous.push(el('span',{textContent:h.noms.map(nomDe).join(', ')+(h.total>h.noms.length?T` et ${h.total-h.noms.length} de plus`:'')}));
 if(h.rien)sous.push(el('span',{textContent:T('Il n\'en reste rien dans le dossier.')}));
 else if(h.pareil)sous.push(el('span',{textContent:un?T('Le fichier est comme avant.'):T('Les fichiers sont comme avant.')}));
 sous.push(...brefs(h.bref||[]));
 return el('div',{className:'ses'+(o?' ouvert':'')},el('div',{className:'his'},el('time',{textContent:hm(h.debut)}),el('div',{className:'quoi'},
  el('div',{className:'tit'},h.ia?el('span',{className:'ia-t',textContent:T('IA')}):un?ext(h.noms[0]):'',el('button',{className:'ouvre',ariaExpanded:direct?null:String(o),ariaHasPopup:direct?'dialog':null,on:direct?voir:()=>ouvrir(o?null:h.cle)},el('b',{textContent:h.ia?h.ia:nom}),h.ia?'':' '+quoi),h.ia||!h.dans?'':el('span',{className:'pale',textContent:T('dans ')+h.dans})),
  h.ia?el('div',{className:'sous'},el('span',{},el('b',{textContent:h.total?nom:''}),' '+quoi)):'',sous.length?el('div',{className:'sous'},...sous):''),el('div',{className:'act'},bout)),
 o?el('div',{className:'det'},h.vue&&h.etapes.length>1?el('div',{className:'chg'},el('p',{textContent:T('Du début à la fin')}),el('button',{className:'lien',textContent:T('Voir'),ariaLabel:T('Voir le changement de ')+nom,on:voir})):'',
  ...(fichiers?h.etapes.flatMap((e,k)=>{const f=fichiers[k]||[];return[h.etapes.length>1?el('h4',{className:'pas',textContent:hm(e.debut)+'  '+etape(e,h.total).replace(/^./,c=>c.toUpperCase())}):'',...f.slice(0,300).map(x=>ligneFichier({id:e.id,debut:e.debut,active:h.active},x)),f.length>300?el('p',{className:'pale',textContent:T`et ${f.length-300} autres fichiers`}):'']}):[el('p',{textContent:T('Lecture...')})])):null)}
function vueHis(d){const f={tout:()=>true,ia:h=>h.ia!==null},l=d.histoires.filter(f[filtreH]),dep=d.sessions.filter(s=>s.genre==='depart');
 return el('div',{},el('div',{className:'filtres',role:'group',ariaLabel:T('Filtrer')},...[['tout',T('Tout')],['ia',T('Par une IA')]].map(([k,t])=>el('button',{className:'lien',textContent:t,ariaPressed:String(filtreH===k),on:()=>{filtreH=k;dessiner()}}))),
 ...parJour(l,h=>h.debut,ligneHistoire),l.length?'':el('p',{className:'pale',style:'padding:8px 0',textContent:filtreH==='ia'?T('Aucune IA n\'a travaillé ici pour l\'instant.'):T('Rien n\'a changé depuis la copie de départ.')}),
 filtreH==='tout'&&dep.length?el('p',{className:'pale debut',textContent:T`Copie de départ faite ${quand(dep[0].debut)}.`}):'')}
const charger=async cle=>Promise.all(cle.split(',').map(async i=>(await api('voir',{session:i})).fichiers));
async function ouvrir(id){ouverte=id;fichiers=null;dessiner();if(id)try{const f=await charger(id);if(ouverte===id){fichiers=f;dessiner()}}catch(e){avis(e.message)}}
function parJour(l,t,f){let j='';return l.flatMap(x=>{const k=jour(t(x)),r=k===j?[f(x)]:[el('h3',{className:'jour',textContent:k}),f(x)];j=k;return r})}
let themeT=0;
function peindre(t){document.documentElement.dataset.theme=t;const x=document.querySelector(`input[name=theme][value=${t}]`);if(x)x.checked=true}
function perdus(){const a=etat.disparus;document.title=(a?'(!) ':'')+'Rembobine';$('perdus').hidden=!a;if(!a)return $('perdus').replaceChildren();const cle=JSON.stringify(a);if($('perdus').dataset.c===cle&&$('perdus').children.length)return;$('perdus').dataset.c=cle;
 $('perdus').replaceChildren(el('div',{},el('b',{textContent:T`${a.n} fichiers ont disparu de ${nomDe(a.dans)}, ${quand(a.quand)}.`}),el('div',{textContent:a.noms.join(', ')+(a.n>3?T` et ${a.n-3} de plus`:'')})),el('div',{className:'act'},el('button',{className:'plein',textContent:T('Récupérer'),ariaLabel:T('Récupérer les fichiers disparus'),on:()=>agir('alerte',{recuperer:true})}),el('button',{textContent:T('C\'était voulu'),on:()=>agir('alerte',{})})))}
function jourBilan(){const b=etat.bilan,l=b?[['modifié',b.modifies],['créé',b.crees],['supprimé',b.supprimes]].filter(x=>x[1]).map(x=>nb(x[1],x[0])):[];$('bilan').hidden=!b||!etat.dossiers.length;$('bilan').textContent=l.length?T("Aujourd'hui, dans tous tes dossiers : ")+l.join(', ')+(b.ia?T`, dont ${b.ia} par une IA`:'')+'.':T("Aujourd'hui, rien n'a changé dans tes dossiers.")}
let versionVue=0;
function protection(){if(versionVue&&versionVue!==etat.version)return location.reload();versionVue=etat.version;perdus();jourBilan();$('soirbt').textContent=etat.soir?T('Désactiver'):T('Activer');$('majtx').textContent=T`Version ${etat.version}. `+(etat.public?T('Rembobine ne contacte GitHub que si tu appuies.'):T('Pas encore publié : double-clique sur le nouveau fichier pour mettre à jour.'));$('majbt').hidden=!etat.public;$('apptx').textContent=etat.appli?T('Ton application date d\'une ancienne version. Ferme-la, puis refais-la.'):T('Une icône, sans Terminal.');$('appbt').textContent=etat.appli?T('Refaire Rembobine.app'):T('Installer Rembobine.app');const ti=JSON.stringify(etat.ias);if(ti!==iasVues){iasVues=ti;$('ias').replaceChildren(listeIA())}const tn=JSON.stringify(etat.interdits);if(tn!==nonVus){nonVus=tn;$('non-ia').replaceChildren(...listeNon())}$('app').hidden=!etat.mac||(etat.appli&&!etat.appli_vieille);if(Date.now()-themeT>4000)peindre(etat.theme);const b=etat.double,e=etat.espace,d=dos();$('alerte').hidden=!!b.chemin&&!b.statut;$('alerte').textContent=b.chemin?T('Deuxième copie arrêtée'):T('Aucune deuxième copie');
 if(document.activeElement!==$('langue'))$('langue').value=etat.langue;
 $('dbl').textContent=!b.chemin?T('Aucune. Si ce disque lâche, les copies partent avec.'):b.statut?b.statut:b.ok?T`Sur ${nomDe(b.chemin)}, à jour ${quand(b.ok)}.`:T`Première copie sur ${nomDe(b.chemin)}...`;$('dbl').title=b.chemin;
 $('dbl').className=!b.chemin||b.statut?'rouge':'pale';$('dbch').textContent=b.chemin?T('Changer'):T('Choisir un disque');$('dbno').hidden=!b.chemin;
 $('dem').textContent=etat.demarrage?T('Rembobine surveille dès l\'ouverture de ta session, même sans cette fenêtre.'):T('Rien n\'est surveillé tant que Rembobine est fermé.');$('dembt').textContent=etat.demarrage?T('Désactiver'):T('Activer');
 if(document.activeElement!==$('jours'))$('jours').value=etat.jours;$('esp').textContent=T`${e.pris.toLocaleString(LOC)} Mo de copies, ${e.libre} Go libres.`;
 $('repbt').hidden=!d;$('reptx').textContent=d?.repetition?T`Dans ${nomDe(d.chemin)}, les IA travaillent sur une copie. Tu acceptes avant que tes fichiers changent.`:d?T`Dans ${nomDe(d.chemin)}, les IA changent directement tes fichiers.`:'';$('repbt').textContent=d?.repetition?T('Désactiver'):T('Activer');$('lieu').parentElement.hidden=!d;if(d){$('lieu').textContent=d.chemin;$('pause').textContent=d.pause?T('Reprendre la surveillance'):T('Arrêter la surveillance')}}
$('repbt').onclick=()=>{const d=dos();agir('repetition',{dossier:d.id,mode:!d.repetition})};
$('pause').onclick=()=>{const d=dos();d.pause?agir('ajouter',{chemin:d.chemin}):agir('pause',{dossier:d.id})};
function dessiner(){const ds=etat.dossiers;if(!ds.some(d=>d.id===choisi))choisi=ds[0]?.id??null;protection();if(!glisse)cassette();
 $('dossiers').replaceChildren(...ds.map(d=>el('button',{ariaCurrent:String(d.id===choisi),textContent:nomDe(d.chemin)+(d.pause?T(' (arrêté)'):d.statut?' !':''),title:d.chemin,on:()=>{choisi=d.id;sup=null;arret=null;ouvrir(null);if(vue==='sup')chargerSup()}})));
 const d=dos(),m=$('main');if(!d){m.replaceChildren(el('h2',{textContent:T('Quel dossier veux-tu protéger ?')}),el('p',{style:'margin:10px 0 18px;max-width:56ch',textContent:T('Tout ce qui y change pourra être annulé. Rien ne part sur internet.')}),el('button',{className:'plein',textContent:T('Choisir un dossier'),on:()=>$('ajouter').click()}));return}
 const mauvaises=d.taches.filter(t=>t.statut==='depassement').length;
 m.replaceChildren(vue!=='ctl'&&d.a_accepter.length?el('button',{className:'attend',on:()=>{vue='ctl';dessiner()}},el('b',{textContent:T('Une IA attend ton accord')}),el('span',{textContent:d.a_accepter[0].demande})):'',d.pause?el('p',{className:'rouge',style:'margin-bottom:14px',textContent:T('La surveillance est arrêtée pour ce dossier.')}):d.statut?el('p',{className:'rouge',style:'margin-bottom:14px',textContent:d.statut}):'',
 el('div',{className:'vues',role:'group',ariaLabel:T('Affichage')},...[['temps',T('Historique')],['dir',T('En direct')],['ctl',T('Contrôle des IA')+(mauvaises+d.a_accepter.length?` (${mauvaises+d.a_accepter.length})`:'')],['ver',T('Versions')],['sup',T('Fichiers supprimés')]].map(([k,t])=>el('button',{textContent:t,ariaPressed:String(vue===k),on:()=>{vue=k;dessiner();if(k==='dir')suivre();if(k==='sup')chargerSup()}}))),
 ...(vue==='dir'?[vueDir(d)]:vue==='sup'?[vueSup(d)]:vue==='ver'?[vueVer(d)]:vue==='ctl'?[vueCtl(d)]:[vueHis(d)]))}
async function chargerSup(){const id=choisi;try{const l=(await api('supprimes',{dossier:id})).fichiers;if(id===choisi){sup=l;if(vue==='sup'&&document.activeElement?.id!=='filtre')dessiner()}}catch(e){avis(e.message)}}
const sceau={verifie:T('Vérifié'),depassement:T('Dépassement'),ouvert:T('Non vérifié'),rien:T('Rien changé'),illisible:T('Incomplet'),attente:T('À accepter'),accepte:T('Accepté'),refuse:T('Refusé')};
const ecart=e=>e.phrase?el('div',{className:'ecart',textContent:e.phrase}):el('div',{className:'ecart'},el('b',{textContent:e.id}),' ',e.detail?el('pre',{textContent:e.detail.join('\n')}):el('span',{textContent:e.cle?`${e.avant} → ${e.apres}${e.note?' ('+e.note+')':''}`:e.note}));
function parFichier(t,l){const g=new Map();l.forEach(e=>{const f=e.fichier||e.id;g.set(f,[...(g.get(f)||[]),e])});return[...g].map(([f,es])=>el('div',{className:'fic'},el('div',{},nomme(f),...es.map(ecart)),es.some(e=>e.cle)?el('button',{className:'lien',textContent:T('Voir'),ariaLabel:T('Voir le changement de ')+f,on:()=>voirChangement({tache:t.id,fichier:f},T('Ce que l\'IA a changé pendant cette tâche.'))}):''))}
function ligneTache(t){const mal=t.statut==='depassement',pas=['ouvert','illisible','refuse'].includes(t.statut),fini=['accepte','refuse'].includes(t.statut);
 return el('div',{className:'ses'},el('div',{className:'lig'},el('time',{textContent:hm(t.debut)}),el('div',{className:'quoi'},el('b',{textContent:LANG==='en'?'“'+(t.vraie||t.demande)+'”':'« '+(t.vraie||t.demande)+' »'}),
  t.vraie&&t.vraie.trim()!==t.demande.trim()?el('div',{className:'pale',textContent:T('Compris par l\'IA : ')+t.demande}):'',
  el('div',{className:'pale',textContent:t.permis.length?T('Avait le droit de changer : ')+t.permis.join(', '):T('L\'IA n\'a pas dit ce qu\'elle avait le droit de changer.')})),el('span',{className:'sceau '+(mal?'mal':pas?'pas':''),textContent:sceau[t.statut]})),
  !fini&&(t.mauvais.length||t.bons.length)?el('div',{className:'det'},...(t.mauvais.length?[el('p',{className:'rouge',textContent:T`${t.nb[1]} changement${t.nb[1]>1?'s':''} non permis`}),...parFichier(t,t.mauvais),el('button',{className:'plein',style:'margin:8px 0',textContent:T('Remettre ce qui dépasse'),on:async()=>{if(await demander(T('Remettre ce qui dépasse ?'),T('Les changements permis restent.\nSi tu as modifié ces fichiers toi-même pendant la tâche, ces changements-là partent aussi. Tu pourras annuler.'),T('Remettre')))agir('corriger',{tache:t.id})}})]:[]),...(t.bons.length?[el('p',{className:'pale',textContent:T('Permis')}),...parFichier(t,t.bons)]:[])):'')}
function brancherIA(x){const code=x.id==='claude-code'||x.id==='codex';return async()=>{if(x.branche){if(await demander(T('Débrancher ')+x.nom+' ?',T('Elle ne pourra plus faire vérifier son travail. Ton historique ne bouge pas.'),T('Débrancher')))agir('brancher',{ia:x.id,retirer:true})}
 else if(await demander(T('Brancher ')+x.nom+' ?',T('Elle pourra faire vérifier ses changements dans tes dossiers surveillés, et remettre ceux qui dépassent ta demande.')+(code?T('\nTes demandes dans ces dossiers seront notées ici, sur cet ordinateur seulement.'):T('\nElle verra ce qui a changé dans ces fichiers pendant sa tâche.')),T('Brancher')))agir('brancher',{ia:x.id})}}
function listeIA(){return el('div',{className:'ias'},...etat.ias.map(x=>el('div',{className:'ia'},el('span',{},el('b',{textContent:x.nom}),x.branche?el('b',{className:'oui',textContent:T('  ✓ branchée')}):''),el('div',{className:'act'},x.vieux?el('button',{className:'plein',textContent:T('Mettre à jour'),title:T('Pour que les dossiers intouchables l\'arrêtent avant qu\'elle agisse'),on:()=>agir('brancher',{ia:x.id})}):'',el('button',{className:'lien',textContent:x.branche?T('Débrancher'):T('Brancher'),ariaLabel:(x.branche?T('Débrancher '):T('Brancher '))+x.nom,on:brancherIA(x)})))),
 el('div',{className:'ia'},el('span',{className:'pale',textContent:etat.ias.length?T('Une autre IA'):T('Aucune IA reconnue ici. Pour une autre :')}),el('button',{className:'lien',textContent:T('Copier le réglage'),on:async()=>{try{await navigator.clipboard.writeText(etat.conf);agir('brancher',{ia:'autre'})}catch(e){avis(T('Copie refusée par le navigateur.'))}}})))}
let iasVues='',nonVus='';
function listeNon(){return[...etat.interdits.map(x=>{const n=x.chemin==='.'?nomDe(x.dans):x.chemin;return el('div',{className:'ia'},el('span',{},el('b',{textContent:n}),x.chemin==='.'?'':el('span',{className:'pale',textContent:' '+T('dans ')+nomDe(x.dans)})),el('button',{className:'lien',textContent:T('Permettre'),ariaLabel:T('Permettre aux IA de changer ')+n,on:async()=>{if(await demander(T`Permettre aux IA de changer « ${n} » ?`,T('Elles pourront de nouveau le modifier si tu le demandes.'),T('Permettre')))agir('interdit',{dossier:x.dossier,chemin:x.chemin,retirer:true})}}))}),
 el('div',{className:'ia'},el('span',{className:'pale',textContent:etat.interdits.length?'':T('Aucun pour l\'instant.')}),el('button',{className:'lien',textContent:T('Protéger un dossier'),on:()=>choisir('interdit',T('Quel dossier les IA ne doivent-elles jamais changer ?'),T('Protéger ce dossier'))}))]}
let dirL=[],dirId=null,dirD=null;
async function suivre(){if(vue!=='dir'||!choisi||document.hidden)return;const d=choisi;if(dirD!==d){dirL=[];dirId=null;dirD=d}
 try{const j=await api('direct',{dossier:d,...(dirId===null?{}:{depuis:dirId})});if(dirD!==d||d!==choisi)return;const neuf=dirId!==null;if(j.dernier!=null)dirId=j.dernier;if(!j.lignes.length&&neuf)return;
  dirL=[...j.lignes.map(x=>({...x,neuf:neuf?Date.now():0})),...[]].reverse().concat(dirL).slice(0,120);if(vue==='dir')dessiner()}catch(e){}}
setInterval(suivre,1000);
function vueDir(d){const hms=t=>date(t).toLocaleTimeString(LOC,{hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).replace(/ h | min /g,':').replace(/ s$/,'');
 return el('div',{className:'direct'},el('p',{className:'vif'+(d.pause?' arret':'')},el('i',{ariaHidden:'true'}),d.pause?T('La surveillance est arrêtée pour ce dossier.'):T('Rembobine regarde ce dossier. Les changements arrivent ici.')),
  ...dirL.map(x=>el('div',{className:'dl '+({'créé':'c','supprimé':'s','modifié':'m','déplacé':'d'})[x.quoi]+(Date.now()-x.neuf<1500?' neuf':'')},el('time',{textContent:hms(x.quand)}),el('div',{className:'quoi'},el('div',{className:'tit'},x.qui==='ia'?el('span',{className:'ia-t',textContent:T('IA')}):'',ext(x.chemin),el('b',{textContent:nomDe(x.chemin)}),x.n>1?el('span',{textContent:T`et ${x.n-1} de plus`}):'',el('span',{className:'mot',textContent:accord(x.quoi,x.n)}),x.chemin.includes('/')?el('span',{className:'pale',textContent:T('dans ')+x.chemin.slice(0,x.chemin.lastIndexOf('/'))}):'',x.interdit?el('b',{className:'rouge',textContent:T('Intouchable !')}):''),
   x.bref?.length?el('div',{className:'sous'},...brefs(x.bref)):''))),dirL.length?'':el('p',{className:'pale',textContent:T('Rien n\'a encore changé. Modifie un fichier pour voir.')}))}
const brefs=l=>l.map(b=>typeof b==='number'?el('span',{textContent:T`et ${b} de plus`}):b.length===1?el('span',{textContent:b[0]}):el('span',{className:'bref'},b[0]?b[0]+' ':'',el('del',{className:'part',textContent:b[1]}),' ',el('ins',{className:'arrive',textContent:b[2]})));
// ce que l'utilisateur a coché, gardé même quand la page se rafraîchit
const choixRep={};
function choixDe(rp){const c=choixRep[rp.id]??={};for(const f of rp.fichiers)if(!(f.chemin in c))c[f.chemin]=f.changements.length?f.changements.map(x=>!!x.permis):!!f.permis;return c}
function carteRep(rp){const c=choixDe(rp),coche=(val,moitie,nom,on)=>{const i=el('input',{type:'checkbox',checked:val,ariaLabel:nom,onchange:e=>{on(e.target.checked);dessiner()}});i.indeterminate=moitie;return i};
 let n=0,t=0;for(const f of rp.fichiers){const v=c[f.chemin];if(Array.isArray(v)){n+=v.filter(Boolean).length;t+=v.length}else{n+=v?1:0;t++}}
 const envoyer=()=>agir('repetition',{id:rp.id,choix:Object.fromEntries(rp.fichiers.map(f=>{const v=c[f.chemin];return[f.chemin,Array.isArray(v)?(v.every(Boolean)?true:f.changements.filter((_,k)=>v[k]).map(x=>x.cle)):v]}).filter(([,v])=>v===true||v.length))});
 return el('section',{className:'rep',ariaLabel:T('À accepter')},el('p',{className:'pale',textContent:T('Une IA a travaillé sur une copie. Tes fichiers n\'ont pas encore changé.')}),el('h3',{textContent:rp.demande}),
  ...rp.fichiers.map(f=>{const v=c[f.chemin],arr=Array.isArray(v),tous=arr?v.every(Boolean):v,un=arr?v.some(Boolean):v;
   return el('div',{className:'fic rf'},el('label',{className:'coche'},coche(!!tous,!tous&&!!un,T('Accepter ')+f.chemin,x=>{c[f.chemin]=arr?v.map(()=>x):x}),el('span',{},nomme(f.chemin),' ',el('span',{className:f.verbe==='supprimé'?'rouge':'pale',textContent:accord(f.verbe,1)+(f.vient?T(' depuis ')+f.vient:'')}))),
    el('div',{className:'act'},f.permis?'':f.changements.some(x=>x.permis)?el('span',{className:'sceau pas',textContent:T('En partie demandé')}):el('span',{className:'sceau mal',textContent:T('Pas demandé')}),f.compare?el('button',{className:'lien',textContent:T('Voir'),ariaLabel:T('Voir le changement de ')+f.chemin,on:()=>voirChangement({repetition:rp.id,fichier:f.chemin},T('Ce que l\'IA propose. Rien n\'a encore changé.'))}):''),
    f.changements.length?el('div',{className:'sousc'},...f.changements.map((x,k)=>el('label',{className:'coche'},coche(v[k],false,x.phrase,y=>{v[k]=y}),el('span',{textContent:x.phrase}),x.permis||f.permis?'':el('b',{className:'rouge',textContent:T('pas demandé')})))):f.phrases?.length?el('div',{className:'sousc'},dit(f.phrases)):'')}),
  rp.total>rp.fichiers.length?el('p',{className:'rouge',textContent:T`${rp.total-rp.fichiers.length} fichiers de plus ne sont pas montrés et ne seront pas acceptés.`}):'',
  el('div',{className:'fin'},el('button',{className:'lien',textContent:T('Tout refuser'),on:async()=>{if(await demander(T('Tout refuser ?'),T('Le travail de l\'IA est jeté. Tes fichiers ne bougent pas.'),T('Tout refuser')))agir('repetition',{id:rp.id,refuser:true})}}),el('button',{className:'plein',disabled:!n,textContent:n===t?T('Tout accepter'):T`Accepter ${n} sur ${t}`,on:envoyer})))}
function vueCtl(d){if(d.a_accepter.length)return el('div',{},...d.a_accepter.map(carteRep),d.taches.length?el('div',{},...parJour(d.taches.filter(t=>t.statut!=='attente'),t=>t.debut,ligneTache)):'');return d.taches.length?el('div',{},...parJour(d.taches,t=>t.debut,ligneTache)):el('div',{},el('p',{style:'max-width:60ch',textContent:T('Aucune IA n\'a encore fait vérifier son travail ici. Une fois branchée, elle déclare ce qu\'elle a le droit de changer, et Rembobine compare avec la réalité.')}),listeIA())}
let motVer='';
function vueVer(d){const liste=el('div'),champ=el('input',{id:'cherche',className:'champ',type:'search',placeholder:T('Nom du fichier'),ariaLabel:T('Chercher un fichier'),value:motVer,style:'width:100%;margin-bottom:16px'});let tour=0;
 const montrer=async()=>{motVer=champ.value;const t=++tour;try{const j=await api('fichiers',{dossier:d.id,mot:motVer});if(t!==tour)return;
  liste.replaceChildren(...(j.fichiers.length?parJour(j.fichiers,x=>x.quand,x=>el('div',{className:'fic'},el('div',{},el('time',{textContent:hm(x.quand)+'  '}),nomme(x.chemin)),el('button',{className:'lien',textContent:T('Voir les versions'),ariaLabel:T('Versions de ')+x.chemin,on:()=>voirVersions(x.chemin)}))):[el('p',{textContent:motVer?T('Aucun fichier modifié ne porte ce nom.'):T('Aucun fichier n\'a encore d\'ancienne version.')})]),j.total>200?el('p',{className:'pale',textContent:T`et ${j.total-200} autres. Cherche un nom.`}):'')}catch(e){avis(e.message)}};
 champ.oninput=montrer;montrer();return el('div',{},champ,liste)}
// une ligne par suppression, pas par fichier : mille fichiers perdus d'un coup tiennent sur une ligne
let supOuvert=new Set(),supCoche=new Set(),supPlus={},supDos=null;
const PAGE_SUP=50,GENRES=[['txt',T('Documents')],['tab',T('Tableaux')],['img',T('Images')],['pdf','PDF'],['son',T('Audio et vidéo')]];let genre='';
const genreDe=c=>{const x=/\.([^./]{1,5})$/.exec(c)?.[1].toLowerCase();return Object.keys(TYPES).find(t=>TYPES[t].split(' ').includes(x))||''};
const nf=n=>n===1?'1 '+T('fichier'):T`${n.toLocaleString(LOC)} fichiers`;
const parNom=new Intl.Collator(LANG,{numeric:true}).compare,parent=c=>c.includes('/')?c.slice(0,c.lastIndexOf('/')):'';
function commun(l){let p=parent(l[0].chemin).split('/');for(const x of l){const q=parent(x.chemin).split('/');let i=0;while(i<p.length&&p[i]===q[i])i++;p=p.slice(0,i)}return p.join('/')}
function vueSup(d){if(supDos!==d.id){supDos=d.id;supOuvert=new Set();supCoche=new Set();supPlus={};genre=''}
 const liste=el('div'),barre=el('div',{className:'barre'}),filtres=el('div',{className:'filtres',role:'group',ariaLabel:T('Type de fichier')}),champ=el('input',{id:'filtre',className:'champ',type:'search',placeholder:T('Nom du fichier ou du dossier'),ariaLabel:T('Chercher un fichier supprimé'),value:filtre,style:'width:100%;margin-bottom:14px'});
 const recup=async c=>{if(c.length>1&&!await demander(T`Récupérer ${c.length.toLocaleString(LOC)} fichiers ?`,T('Ils retournent exactement où ils étaient.'),T('Récupérer')))return;supCoche.clear();agir('recuperer',{dossier:d.id,chemins:c})};
 const cocher=(l,v)=>{l.forEach(x=>v?supCoche.add(x.chemin):supCoche.delete(x.chemin));montrer()};
 const boite=(l,nom)=>{const n=l.filter(x=>supCoche.has(x.chemin)).length,b=el('input',{type:'checkbox',checked:n===l.length,ariaLabel:nom,onchange:()=>{const k=nom;cocher(l,b.checked);[...liste.querySelectorAll('input')].find(x=>x.ariaLabel===k)?.focus()}});b.indeterminate=n>0&&n<l.length;return b};
 const ouvrirL=(k)=>{supOuvert.has(k)?supOuvert.delete(k):supOuvert.add(k);montrer();[...liste.querySelectorAll('[data-k]')].find(x=>x.dataset.k===k)?.focus()};
 const fichiersDe=(v,k)=>{const n=supPlus[k]||PAGE_SUP,l=[...v].sort((a,b)=>parNom(a.chemin,b.chemin));return[...l.slice(0,n).map(x=>el('label',{className:'choix'},boite([x],T('Choisir ')+x.chemin),nomme(nomDe(x.chemin)))),l.length>n?el('button',{className:'lien',style:'margin:8px 0','data-k':'plus'+k,textContent:T`Afficher ${Math.min(PAGE_SUP,l.length-n)} de plus sur ${l.length-n}`,on:()=>{supPlus[k]=n+PAGE_SUP;montrer();[...liste.querySelectorAll('[data-k]')].find(x=>x.dataset.k==='plus'+k)?.focus()}}):'']};
 const dedans=(l,base,k)=>{const g=new Map();l.forEach(x=>{const p=parent(x.chemin);g.has(p)?g.get(p).push(x):g.set(p,[x])});if(g.size===1)return fichiersDe(l,k);
  const tous=[...g].sort((a,b)=>parNom(a[0],b[0])),n=supPlus['d'+k]||PAGE_SUP;
  return[...tous.slice(0,n).flatMap(([p,v])=>{const c=k+'/'+p,o=supOuvert.has(c),nom=(base&&p.startsWith(base+'/')?p.slice(base.length+1):p===base?T('Directement ici'):p)||T('Directement ici');return[el('div',{className:'choix'},boite(v,T('Choisir le dossier ')+nom),el('button',{className:'plie','data-k':c,ariaExpanded:String(o),on:()=>ouvrirL(c)},el('b',{textContent:nom}),' ',el('span',{className:'pale',textContent:nf(v.length)}))),o?el('div',{className:'creux'},...fichiersDe(v,c)):'']}),
   tous.length>n?el('button',{className:'lien',style:'margin:8px 0',textContent:T`Afficher ${Math.min(PAGE_SUP,tous.length-n)} de plus sur ${tous.length-n}`,on:()=>{supPlus['d'+k]=n+PAGE_SUP;montrer()}}):'']};
 const bloc=l=>{const t=l[0].quand,k='s'+l[0].session,o=supOuvert.has(k),base=commun(l);
  if(l.length===1)return el('div',{className:'fic sup1'},el('div',{},el('time',{textContent:hm(t)+'  '}),l[0].ia?el('span',{className:'ia-t',textContent:T('IA')}):'',' ',nomme(l[0].chemin)),el('button',{className:'lien',textContent:T('Récupérer'),ariaLabel:T('Récupérer ')+l[0].chemin,on:()=>recup([l[0].chemin])}));
  const types=new Map();l.forEach(x=>{const e=/\.([^./]{1,5})$/.exec(nomDe(x.chemin))?.[1].toLowerCase()||T('autres');types.set(e,(types.get(e)||0)+1)});const ty=[...types].sort((a,b)=>b[1]-a[1]);
  return el('div',{className:'evt'},el('div',{className:'fic'},el('div',{},el('div',{className:'tit'},el('time',{textContent:hm(t)}),l[0].ia?el('span',{className:'ia-t',textContent:T('IA')}):'',el('b',{textContent:nf(l.length)}),base?el('span',{className:'pale',textContent:T('dans ')+base}):''),el('div',{className:'pale',textContent:ty.slice(0,4).map(([e,n])=>`${n.toLocaleString(LOC)} ${e}`).join(', ')+(ty.length>4?', ...':'')})),
   el('div',{className:'act'},el('button',{className:'lien','data-k':k,ariaExpanded:String(o),textContent:o?T('Refermer'):T('Choisir'),ariaLabel:(o?T('Refermer'):T('Choisir'))+' '+nf(l.length)+' '+quand(t),on:()=>ouvrirL(k)}),el('button',{className:'plein',textContent:T`Récupérer les ${l.length.toLocaleString(LOC)}`,on:()=>recup(l.map(x=>x.chemin))}))),
   o?el('div',{className:'det'},el('label',{className:'choix'},boite(l,T('Tout cocher')),el('b',{textContent:T('Tout cocher')})),...dedans(l,base,k)):'')};
 const montrer=()=>{filtre=champ.value;const mots=filtre.toLowerCase().split(/\s+/).filter(Boolean),trouve=(sup||[]).filter(x=>mots.every(m=>x.chemin.toLowerCase().includes(m))),l=trouve.filter(x=>!genre||genreDe(x.chemin)===genre);
  const la=new Set((sup||[]).map(x=>x.chemin));if(sup)for(const c of supCoche)if(!la.has(c))supCoche.delete(c);
  const ici=GENRES.filter(([g])=>genre===g||(sup||[]).some(x=>genreDe(x.chemin)===g));filtres.hidden=!sup||sup.length<10||ici.length<2;
  filtres.replaceChildren(...[['',T('Tout')],...ici].map(([g,t])=>el('button',{className:'lien',ariaPressed:String(genre===g),textContent:t,on:()=>{genre=g;montrer();filtres.querySelector('[aria-pressed=true]')?.focus()}})));
  const g=new Map();l.forEach(x=>{g.has(x.session)?g.get(x.session).push(x):g.set(x.session,[x])});const ev=[...g.values()],n=supPlus.ev||PAGE_SUP,cherche=mots.length||genre;
  liste.replaceChildren(...(!sup?[el('p',{textContent:T('Lecture...')})]:!l.length?[el('p',{textContent:cherche?T('Aucun fichier supprimé ne correspond.'):T('Rien n\'a été supprimé ici.')})]:[
   ev.length>1?el('div',{className:'fic'},el('span',{className:'pale',textContent:cherche?T`${l.length.toLocaleString(LOC)} fichiers trouvés`:T`${l.length.toLocaleString(LOC)} fichiers supprimés en ${ev.length} fois`}),el('button',{className:'lien',textContent:T`Récupérer les ${l.length.toLocaleString(LOC)} fichiers`,on:()=>recup(l.map(x=>x.chemin))})):'',
   ...parJour(ev.slice(0,n),x=>x[0].quand,bloc),ev.length>n?el('button',{className:'lien',textContent:T('Voir plus ancien'),on:()=>{supPlus.ev=n+PAGE_SUP;montrer()}}):'']));
  const c=[...supCoche];barre.hidden=!c.length;barre.replaceChildren(el('b',{role:'status',textContent:LANG==='en'?`${c.length} selected`:`${c.length} fichier${c.length>1?'s':''} coché${c.length>1?'s':''}`}),el('div',{className:'act'},el('button',{className:'lien',textContent:T('Décocher'),on:()=>{supCoche.clear();montrer()}}),el('button',{className:'plein',textContent:T('Récupérer la sélection'),on:()=>recup(c)})))};
 champ.oninput=montrer;montrer();return el('div',{},etat.de_cote?el('div',{className:'fic det',style:'margin-bottom:18px;padding:14px 16px'},el('div',{},el('b',{textContent:T`Copies gardées après une panne : ${etat.de_cote}`}),el('div',{className:'pale',textContent:T('L\'historique a été abîmé et ne les connaît plus. Rembobine peut les mettre dans un dossier, avec leur nom s\'il se lit encore.')})),el('button',{className:'lien',textContent:T('Les mettre dans un dossier'),on:()=>agir('retrouver',{dossier:d.id})})):'',champ,filtres,liste,barre)}
async function rafraichir(){try{const j=await api('etat'),t=JSON.stringify(j);$('lien').textContent=j.par==='appli'?T('La surveillance tourne tant que Rembobine est dans le Dock.'):j.demarrage?'':T('Garde le Terminal ouvert : le fermer arrête la surveillance.');
 if(t!==brut&&!['filtre','cherche'].includes(document.activeElement?.id)){brut=t;etat=j;if(ouverte){const d=etat.dossiers.find(x=>x.id===choisi),pre=ouverte.split(',')[0],h=d?.histoires.find(x=>x.cle.split(',')[0]===pre);ouverte=h?h.cle:null;fichiers=h?await charger(h.cle):null}dessiner();if(vue==='sup')chargerSup()}}
 catch(e){brut='';if(e instanceof TypeError){avis(T('Rembobine est fermé.')+(etat?.demarrage?T(' Seule la surveillance automatique peut encore tourner.'):T(' Plus rien n\'est surveillé.')))}else avis(e.message)}}
async function explorer(chemin){try{const j=await api('explorer',chemin?{chemin}:{});ici=j.chemin;$('disques').replaceChildren(...j.disques.map(s=>el('button',{className:'lien',textContent:s.nom,on:()=>explorer(s.chemin)})));$('ici').textContent=ici;$('sous').replaceChildren(...(j.parent?[el('button',{textContent:T('↑ Remonter'),on:()=>explorer(j.parent)})]:[]),...j.sous.map(s=>el('button',{textContent:s.nom,on:()=>explorer(s.chemin)})));$('sous').scrollTop=0}catch(e){avis(e.message)}}
const choisir=(b,t,bt)=>{but=b;$('cht').textContent=t;$('prendre').textContent=bt;explorer(b==='interdit'?dos()?.chemin:undefined);$('choix').showModal()};
$('ajouter').onclick=()=>choisir('ajouter',T('Quel dossier surveiller ?'),T('Surveiller ce dossier'));
$('dbch').onclick=()=>choisir('double',T('Où mettre la deuxième copie ?'),T('La mettre ici'));
$('fermer').onclick=()=>$('choix').close();$('prendre').onclick=()=>{$('choix').close();agir(but,{chemin:ici})};
$('dbno').onclick=async()=>{if(await demander(T('Arrêter la deuxième copie ?'),T('Les prochains changements ne seront gardés que sur cet ordinateur.'),T('Arrêter')))agir('double',{chemin:''})};
$('appbt').onclick=()=>agir('application',{});
$('soirbt').onclick=()=>agir('soir',{actif:!etat.soir});
$('majbt').onclick=async()=>{avis(T('Je regarde sur GitHub...'));let j;try{j=await api('maj',{},true)}catch(e){return avis(e.message)}if(!j.version)return avis(j.messages.join('\n'));$('avis').textContent='';if(await demander(T`Installer la version ${j.version} ?`,T('Rembobine vérifie le fichier, puis redémarre tout seul. Ton historique ne bouge pas.'),T('Installer')))agir('maj',{installer:true})};
addEventListener('hashchange',()=>location.reload());
$('dembt').onclick=()=>agir('demarrage',{actif:!etat.demarrage});
$('themes').append(...[['auto',T('Auto')],['lagon',T('Lagon')],['grenade',T('Grenade')],['fougere',T('Fougère')],['large',T('Grand large')],['figue',T('Figue')],['brume',T('Brume')],['contraste',T('Contraste')]].map(([k,t])=>el('label',{},el('input',{type:'radio',name:'theme',value:k,onchange:()=>{themeT=Date.now();if(etat)etat.theme=k;brut='';peindre(k);api('theme',{nom:k},true).catch(e=>avis(e.message))}}),el('span',{className:'ech','data-theme':k},el('i',{})),t)));
$('langue').onchange=()=>api('langue',{nom:$('langue').value},true).then(()=>location.reload()).catch(e=>avis(e.message));
$('regler').onclick=$('alerte').onclick=()=>$('prot').showModal();$('rf').onclick=()=>$('prot').close();
$('jours').onchange=async()=>{const s=$('jours'),j=+s.value,a=etat.jours;if(j&&(!a||j<a)&&!await demander(T('Garder moins longtemps ?'),T`Les versions de plus de ${j} jours seront effacées pour toujours.`,T('Effacer les vieilles versions'))){s.value=a;return}agir('jours',{jours:j})};
(async()=>{for(;;){if(!occupe)await rafraichir();await new Promise(r=>setTimeout(r,1500))}})();
}</script></body></html>"""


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
