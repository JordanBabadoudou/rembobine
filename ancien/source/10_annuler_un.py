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


