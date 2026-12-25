# ---------------------------------------------------------------- l'application Mac
#
# Fabriquée par le Mac lui-même (osacompile), donc sans avertissement de téléchargement.
# Le programme reste dans DEPOT : une mise à jour ne change pas l'application ni ses permissions.

ICONE = """@@icone.b64@@"""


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


