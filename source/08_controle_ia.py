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


