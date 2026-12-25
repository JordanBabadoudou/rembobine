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


