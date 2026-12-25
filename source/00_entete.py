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


