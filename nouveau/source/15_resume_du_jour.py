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


