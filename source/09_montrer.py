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


