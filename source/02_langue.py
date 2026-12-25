# ---------------------------------------------------------------- langue
#
# Le programme parle français à l'intérieur ; tr() traduit au moment d'afficher. Un historique écrit
# en français s'affiche donc en anglais dès qu'on change de langue. {x} = texte gardé tel quel,
# {x~} = texte à traduire aussi, {k} = un nombre.

LANGUE = os.environ.get("REMBOBINE_LANGUE", "fr")
LANGUES = ("auto", "fr", "en")
@@textes_commandes.py@@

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


