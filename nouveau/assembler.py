"""Assemble les sources en un seul fichier : python3 assembler.py

Les morceaux de source/ sont mis bout à bout dans l'ordre de leur numéro. Ils partagent
le même espace de noms : ce ne sont pas des modules à importer un par un.
Une marque @@nom@@ est remplacée par le fichier de ce nom.
"""
import re
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
SOURCE = ICI / "source"


def lire(f):
    def inclure(m):
        x = next((d / m[1] for d in (SOURCE, SOURCE / "page") if (d / m[1]).exists()), None)
        if not x:
            sys.exit(f"{f.name} demande {m[1]}, introuvable.")
        return lire(x)
    return re.sub(r"@@([\w.]+)@@", inclure, f.read_text(encoding="utf-8"))


def assembler():
    return "".join(lire(f) for f in sorted(SOURCE.glob("[0-9][0-9]_*.py")))


if __name__ == "__main__":
    texte, cible = assembler(), ICI / "rembobine.py"
    compile(texte, "rembobine.py", "exec")
    if "--verifier" in sys.argv:
        sys.exit(0 if cible.read_text(encoding="utf-8") == texte else "rembobine.py n'est pas à jour : lance python3 assembler.py")
    cible.write_text(texte, encoding="utf-8")
    print(f"rembobine.py : {len(texte.splitlines())} lignes")
