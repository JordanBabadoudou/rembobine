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


