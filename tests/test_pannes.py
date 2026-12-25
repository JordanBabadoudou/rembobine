"""Les pannes d'abord : python3 -m unittest discover tests

Aucune dépendance. Chaque test travaille dans un dossier temporaire.
"""
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROGRAMME = Path(__file__).resolve().parent.parent / "rembobine.py"


class Pannes(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.dossier = self.base / "Documents"
        self.dossier.mkdir()
        self.depot = self.base / "depot"
        self.env = {**os.environ, "HOME": str(self.base), "USERPROFILE": str(self.base), "REMBOBINE_DEPOT": str(self.depot),
                    "REMBOBINE_LANGUE": "fr", "PYTHONIOENCODING": "utf-8"}

    def tearDown(self):
        self.temp.cleanup()

    def lancer(self, *args, code=None):
        cmd = [sys.executable, "-c", code] if code else [sys.executable, str(PROGRAMME), *args]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=self.env, cwd=PROGRAMME.parent, timeout=60)

    def surveiller(self):
        return subprocess.Popen([sys.executable, str(PROGRAMME), "surveiller", str(self.dossier)], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def tant_que(self, condition, secondes=30):
        fin = time.time() + secondes
        while time.time() < fin:
            if condition():
                return
            time.sleep(.2)
        self.fail("trop long")

    def etat(self):
        """{chemin: empreinte} de ce que Rembobine connaît en ce moment."""
        if not (self.depot / "journal.db").exists():
            return {}
        c = sqlite3.connect(self.depot / "journal.db", timeout=10)
        try:
            return dict(c.execute("SELECT chemin, hash FROM etat"))
        except sqlite3.OperationalError:            # pas encore créé
            return {}
        finally:
            c.close()

    def observer(self, *attendus):
        """Surveille jusqu'à ce que la liste des fichiers connus soit celle attendue."""
        p = self.surveiller()
        try:
            self.tant_que(lambda: set(self.etat()) == set(attendus))
        finally:
            p.kill()
            p.wait()

    def copie(self, h):
        return self.depot / "objets" / h[:2] / h

    def test_fichier_supprime_revient_identique(self):
        contenu = os.urandom(50_000)
        (self.dossier / "photo.jpg").write_bytes(contenu)
        self.observer("photo.jpg")
        (self.dossier / "photo.jpg").unlink()
        self.observer()
        r = self.lancer("recuperer", str(self.dossier), "photo.jpg", "--oui")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.dossier / "photo.jpg").read_bytes(), contenu)

    def test_arrete_en_pleine_copie(self):
        """Tué six fois pendant qu'il copie : rien ne manque et aucune copie n'est abîmée."""
        noms = [f"{i}.bin" for i in range(60)]
        for n in noms:
            (self.dossier / n).write_bytes(os.urandom(200_000))
        for k in range(6):
            p = self.surveiller()
            time.sleep(.2 + k * .08)
            (self.dossier / noms[k]).write_bytes(os.urandom(150_000))
            p.kill()
            p.wait()
        import hashlib
        vrai = {n: hashlib.sha256((self.dossier / n).read_bytes()).hexdigest() for n in noms}
        p = self.surveiller()
        try:
            self.tant_que(lambda: self.etat() == vrai)
        finally:
            p.kill()
            p.wait()
        for n, h in vrai.items():
            self.assertEqual(self.copie(h).read_bytes(), (self.dossier / n).read_bytes(), n)

    def test_journal_abime(self):
        (self.dossier / "a.txt").write_text("important", encoding="utf-8")
        self.observer("a.txt")
        r = self.lancer(code="import rembobine as R; db = R.ouvrir(); R.sauver_journal(db); db.close()")
        self.assertEqual(r.returncode, 0, r.stderr)
        for reste in ("journal.db-wal", "journal.db-shm"):
            (self.depot / reste).unlink(missing_ok=True)
        j = self.depot / "journal.db"
        b = j.read_bytes()
        j.write_bytes(b[:4096] + os.urandom(len(b) - 4096))
        self.assertEqual(self.lancer("liste").returncode, 0)
        self.assertIn("a.txt", self.etat())
        self.assertTrue(list(self.depot.glob("journal.db.abime-*")), "l'ancien journal doit être gardé de côté")

    def test_disque_plein(self):
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        r = self.lancer(code=f"""
import rembobine as R
R.RESERVE = 10 ** 18
db = R.ouvrir()
try:
    R.trouver_dossier(db, {str(self.dossier)!r}, creer=True)
    R.examiner(db, R.trouver_dossier(db, {str(self.dossier)!r}))
except R.Erreur as e:
    print(e)
""")
        self.assertIn("Disque plein", r.stdout, r.stderr)
        self.assertEqual((self.dossier / "a.txt").read_text(encoding="utf-8"), "a")

    def objets(self):
        return {p.name for p in (self.depot / "objets").glob("*/*")}

    def abimer(self, avec_sauvegarde, comment="abime"):
        """Deux fichiers supprimés, puis un accident sur le journal, puis le ménage de l'heure suivante."""
        for n in ("vieux.txt", "autre.txt"):
            (self.dossier / n).write_text("contenu de " + n, encoding="utf-8")
        self.observer("vieux.txt", "autre.txt")
        if avec_sauvegarde:
            self.lancer(code="import rembobine as R; db = R.ouvrir(); R.sauver_journal(db); db.close()")
        (self.dossier / "recent.txt").write_text("arrivé après la sauvegarde", encoding="utf-8")
        self.observer("vieux.txt", "autre.txt", "recent.txt")
        (self.dossier / "recent.txt").unlink()
        (self.dossier / "vieux.txt").unlink()
        self.observer("autre.txt")
        avant = self.objets()
        self.assertEqual(len(avant), 3)
        if not avec_sauvegarde:
            (self.depot / "journal.sauve").unlink(missing_ok=True)
        for reste in ("journal.db-wal", "journal.db-shm"):
            (self.depot / reste).unlink(missing_ok=True)
        j = self.depot / "journal.db"
        j.unlink() if comment == "efface" else j.write_bytes(b"n'importe quoi" * 500)
        r = self.lancer(code="import rembobine as R; db = R.ouvrir(); R.entretien(db); R.ramasser(db); db.close(); "
                             "db = R.ouvrir(); R.ramasser(db); db.close()")
        self.assertEqual(r.returncode, 0, r.stderr)
        return avant

    def test_menage_apres_journal_abime_sans_sauvegarde(self):
        avant = self.abimer(avec_sauvegarde=False)
        self.assertEqual(self.objets(), avant)

    def test_menage_apres_journal_abime_avec_sauvegarde(self):
        avant = self.abimer(avec_sauvegarde=True)
        self.assertEqual(self.objets(), avant)

    def test_menage_apres_journal_efface(self):
        avant = self.abimer(avec_sauvegarde=True, comment="efface")
        self.assertEqual(self.objets(), avant)
        self.assertIn("autre.txt", self.etat())     # reparti de la sauvegarde

    def test_copies_mises_de_cote_finissent_par_partir(self):
        self.abimer(avec_sauvegarde=False)
        self.lancer(code="import rembobine as R, time; vrai = time.time; time.time = lambda: vrai() + R.DE_COTE + 60; "
                         "db = R.ouvrir(); R.ramasser(db); db.close()")
        self.assertEqual(self.objets(), set())

    def presque_plein(self, suite):
        return self.lancer(code=f"""
import rembobine as R
db = R.ouvrir()
d = lambda: R.trouver_dossier(db, {str(self.dossier)!r})
R.examiner(db, d())
R.RESERVE = 10 ** 18
{suite}
""")

    def test_disque_presque_plein_annuler_marche_quand_meme(self):
        for n in ("petit.txt", "touche.txt"):
            (self.dossier / n).write_text("avant " + n, encoding="utf-8")
        self.observer("petit.txt", "touche.txt")
        (self.dossier / "petit.txt").unlink()
        self.observer("touche.txt")
        (self.dossier / "nouveau.bin").write_bytes(os.urandom(5000))
        # nouveau.bin et touche.txt n'ont plus de place pour être copiés
        r = self.lancer(code=f"""
import rembobine as R
from pathlib import Path
R.RESERVE = 10 ** 18
db = R.ouvrir()
dossier = Path({str(self.dossier)!r})
(dossier / "touche.txt").write_text("travail pas encore copié", encoding="utf-8")
s = db.execute("SELECT session FROM changements WHERE chemin='petit.txt' AND apres IS NULL").fetchone()[0]
R.main(["annuler", str(s), "--oui"])
d = R.trouver_dossier(db, str(dossier))
print("NOTÉ", db.execute("SELECT count(*) FROM changements c JOIN sessions s ON s.id=c.session WHERE s.genre='retour' AND c.chemin='petit.txt'").fetchone()[0])
""")
        self.assertEqual((self.dossier / "petit.txt").read_text(encoding="utf-8"), "avant petit.txt", r.stdout + r.stderr)
        self.assertEqual((self.dossier / "touche.txt").read_text(encoding="utf-8"), "travail pas encore copié")
        self.assertIn("nouveau.bin", r.stdout)          # signalé
        self.assertIn("NOTÉ 1", r.stdout, r.stdout + r.stderr)   # le retour est lui-même annulable

    def test_disque_presque_plein_ne_remplace_pas_un_travail_sans_copie(self):
        (self.dossier / "a.txt").write_text("un", encoding="utf-8")
        self.observer("a.txt")
        r = self.presque_plein(f"""
from pathlib import Path
f = Path({str(self.dossier / "a.txt")!r})
h = db.execute("SELECT hash FROM etat WHERE chemin='a.txt'").fetchone()[0]
f.write_text("mon travail, jamais copié", encoding="utf-8")
_, ill = R.examiner(db, d())
R.restaurer(db, d(), {{"a.txt": (h, None)}}, "essai", ill)
""")
        self.assertEqual((self.dossier / "a.txt").read_text(encoding="utf-8"), "mon travail, jamais copié", r.stdout + r.stderr)
        self.assertIn("le disque est presque plein", r.stdout, r.stdout + r.stderr)

    def test_disque_presque_plein_note_les_suppressions(self):
        for n in ("a.txt", "b.txt"):
            (self.dossier / n).write_text(n, encoding="utf-8")
        self.observer("a.txt", "b.txt")
        r = self.presque_plein(f"""
from pathlib import Path
f = Path({str(self.dossier)!r})
(f / "a.txt").unlink()
(f / "gros.bin").write_bytes(b"x" * 9000)
R.examiner(db, d())
print("SUPPRIMÉ", [c["chemin"] for c in R.supprimes(db, d())])
R.RESERVE = 0
R.examiner(db, d())
print("COPIÉ", "gros.bin" in R.etat_actuel(db, d()))
""")
        self.assertIn("SUPPRIMÉ ['a.txt']", r.stdout, r.stdout + r.stderr)
        self.assertIn("COPIÉ True", r.stdout, r.stdout + r.stderr)

    # --- une IA ne commence pas si un fichier n'a pas de copie

    IA = "from pathlib import Path; Path('travail.txt').write_text('écrasé par une IA', encoding='utf-8')"

    def disque_presque_plein(self, suite):
        """travail.txt a une vieille copie, mais sa version actuelle n'en a pas."""
        f = self.dossier / "travail.txt"
        f.write_text("vieux", encoding="utf-8")
        self.observer("travail.txt")
        f.write_text("mon travail, jamais copié", encoding="utf-8")
        return self.lancer(code=f"""
import sys, io, json
import rembobine as R
R.RESERVE = 10 ** 18
DOSSIER = {str(self.dossier)!r}
IA = [sys.executable, "-c", {self.IA!r}]
{suite}
""")

    def test_lancer_refuse_si_un_fichier_na_pas_de_copie(self):
        r = self.disque_presque_plein("print('CODE', R.main(['lancer', DOSSIER, '--', *IA]))")
        self.assertEqual((self.dossier / "travail.txt").read_text(encoding="utf-8"), "mon travail, jamais copié", r.stdout + r.stderr)
        self.assertIn("CODE 2", r.stdout, r.stdout + r.stderr)
        self.assertIn("travail.txt", r.stdout)

    def test_lancer_quand_meme_ne_pretend_pas_que_rien_na_change(self):
        r = self.disque_presque_plein("R.main(['lancer', '--sans-copie', DOSSIER, '--', *IA])")
        self.assertEqual((self.dossier / "travail.txt").read_text(encoding="utf-8"), "écrasé par une IA", r.stdout + r.stderr)
        self.assertNotIn("aucun changement", r.stdout.lower())
        self.assertIn("incomplet", r.stdout.lower(), r.stdout)

    def test_lancer_arrete_lia_si_le_disque_se_remplit(self):
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        ia = ("import time; from pathlib import Path; Path('gros.bin').write_bytes(b'x' * 9000); time.sleep(20); "
              "Path('trop-tard.txt').write_text('x')")
        r = self.lancer(code=f"""
import sys, threading
import rembobine as R
threading.Timer(.4, lambda: setattr(R, 'RESERVE', 10 ** 18)).start()
print('CODE', R.main(['lancer', {str(self.dossier)!r}, '--', sys.executable, '-c', {("import time; time.sleep(1.5); " + ia)!r}]))
""")
        self.assertFalse((self.dossier / "trop-tard.txt").exists(), r.stdout + r.stderr)
        self.assertIn("arrêtée", r.stdout, r.stdout + r.stderr)

    def test_une_ia_branchee_est_prevenue(self):
        r = self.disque_presque_plein("""
db = R.ouvrir()
try:
    print("ACCEPTÉ", R.outil(db, "commencer", {"dossier": DOSSIER, "demande": "essai", "permis": ["travail.txt"]}))
except R.Erreur as e:
    print("REFUSÉ", e)
""")
        self.assertIn("REFUSÉ", r.stdout, r.stdout + r.stderr)
        self.assertIn("travail.txt", r.stdout)

    def test_claude_code_est_arrete_avant_decraser(self):
        r = self.disque_presque_plein("""
def crochet(e):
    sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps({"cwd": DOSSIER, "session_id": "s", **e}).encode()))
    R.cmd_crochet(R.ouvrir(), None)
crochet({"hook_event_name": "UserPromptSubmit", "prompt": "change travail"})
print("AVANT")
crochet({"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": DOSSIER + "/travail.txt", "content": "x"}})
print("AUTRE")
crochet({"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": DOSSIER + "/nouveau.txt", "content": "x"}})
""")
        milieu, _, fin = r.stdout.partition("AVANT")[2].partition("AUTRE")
        self.assertIn("deny", milieu, r.stdout + r.stderr)
        self.assertNotIn("deny", fin)

    # --- journal abîmé pendant la surveillance

    def test_journal_abime_nimporte_ou(self):
        """Chaque page du journal est abîmée à son tour. La surveillance doit toujours finir par noter un nouveau fichier."""
        import shutil
        for i in range(40):
            (self.dossier / f"fichier {i}.txt").write_text(str(i), encoding="utf-8")
        self.observer(*[f"fichier {i}.txt" for i in range(40)])
        self.lancer(code="import rembobine as R; db = R.ouvrir(); R.sauver_journal(db); db.close()")
        for reste in ("journal.db-wal", "journal.db-shm"):
            (self.depot / reste).unlink(missing_ok=True)
        propre = self.base / "propre"
        shutil.copytree(self.depot, propre)
        c = sqlite3.connect(self.depot / "journal.db")
        page = c.execute("PRAGMA page_size").fetchone()[0]
        c.close()
        pages = (propre / "journal.db").stat().st_size // page
        self.assertGreater(pages, 10)
        rates = []
        for n in range(pages):
            shutil.rmtree(self.depot)
            shutil.copytree(propre, self.depot)
            with open(self.depot / "journal.db", "r+b") as f:
                f.seek(n * page)
                f.write(b"\xa5" * page)
            nouveau = self.dossier / f"nouveau {n}.txt"
            nouveau.write_text("à protéger", encoding="utf-8")
            p = self.surveiller()
            fin, vu = time.time() + 12, False
            while time.time() < fin and not vu:
                time.sleep(.2)
                try:
                    vu = nouveau.name in self.etat()
                except sqlite3.DatabaseError:
                    pass
            p.kill()
            p.wait()
            nouveau.unlink()
            if not vu:
                rates.append(n)
        self.assertEqual(rates, [], f"pages mal réparées, sur {pages}")

    def test_journal_abime_pendant_que_ca_tourne(self):
        """Le programme a déjà ouvert le journal quand l'accident arrive, dans la fenêtre comme dans le Terminal."""
        for commande in (["surveiller", str(self.dossier)], ["fenetre", "--sans-navigateur", "--port", "0"]):
            with self.subTest(commande[0]):
                (self.dossier / "a.txt").write_text(commande[0], encoding="utf-8")
                p = subprocess.Popen([sys.executable, str(PROGRAMME), *commande], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    self.tant_que(lambda: "a.txt" in self.etat())
                    time.sleep(2)
                    j = self.depot / "journal.db"
                    with open(j, "r+b") as f:
                        f.seek(0)
                        f.write(b"\xa5" * j.stat().st_size)
                    (self.dossier / f"apres {commande[0]}.txt").write_text("à protéger", encoding="utf-8")

                    def vu():
                        try:
                            return f"apres {commande[0]}.txt" in self.etat()
                        except sqlite3.DatabaseError:
                            return False
                    self.tant_que(vu, 20)
                finally:
                    p.kill()
                    p.wait()

    def test_repartir_a_neuf_surveille_encore(self):
        """Sans sauvegarde, la liste des dossiers est relue dans le journal abîmé."""
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        c = sqlite3.connect(self.depot / "journal.db")
        page = c.execute("PRAGMA page_size").fetchone()[0]
        n = c.execute("SELECT rootpage FROM sqlite_master WHERE name='changements'").fetchone()[0]
        c.close()
        with open(self.depot / "journal.db", "r+b") as f:
            f.seek((n - 1) * page)
            f.write(b"\xa5" * page)
        (self.depot / "journal.sauve").unlink(missing_ok=True)
        p = subprocess.Popen([sys.executable, str(PROGRAMME), "fenetre", "--sans-navigateur", "--port", "0"], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.tant_que(lambda: "a.txt" in self.etat(), 20)
        finally:
            p.kill()
            p.wait()

    def test_journal_abime_au_demarrage_de_la_fenetre(self):
        """L'ouverture du journal échoue au tout premier essai : la surveillance recommence au lieu de s'arrêter."""
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        (self.dossier / "b.txt").write_text("b", encoding="utf-8")
        r = self.lancer(code="""import rembobine as R, sqlite3, threading, time
vrai, essais = R.ouvrir, []
def ouvrir():
    essais.append(1)
    if len(essais) == 1:
        raise sqlite3.DatabaseError("file is not a database")
    return vrai()
R.ouvrir, arret = ouvrir, threading.Event()
t = threading.Thread(target=R.veiller, args=(arret,), daemon=True)
t.start()
time.sleep(5)
print("vivante", t.is_alive())
arret.set()
t.join(10)""")
        self.assertIn("vivante True", r.stdout, r.stderr)
        self.assertIn("b.txt", self.etat())

    def test_ouverture_sans_chercher_le_nom_reseau(self):
        """Cette recherche peut bloquer longtemps : la fenêtre ne doit jamais la faire."""
        r = self.lancer(code="""import rembobine as R, socket
def getfqdn(*a): raise SystemExit("recherche du nom")
socket.getfqdn = getfqdn
s = R.Serveur(("127.0.0.1", 0), R.Page)
print("ouvert", s.server_address[1] == s.server_port > 0)
s.server_close()""")
        self.assertIn("ouvert True", r.stdout, r.stderr)

    def test_reprise_rapide_apres_une_reparation_lente(self):
        """Une réparation de 3 s ne doit pas être suivie d'une longue pause sans surveillance."""
        r = self.lancer(code=f"""import rembobine as R, argparse, sqlite3, threading, time
vrai, tours, repare = R.un_tour, [], []
def un_tour(*a):
    tours.append(time.time())
    if len(tours) == 1:
        raise sqlite3.DatabaseError("database disk image is malformed")
    return vrai(*a)
def reparer():
    time.sleep(3)
    repare.append(time.time())
R.un_tour, R.reparer = un_tour, reparer
a = argparse.Namespace(dossiers=[{str(self.dossier)!r}], fond=False)
threading.Thread(target=lambda: R.cmd_surveiller(R.ouvrir(), a), daemon=True).start()
fin = time.time() + 12
while len(tours) < 2 and time.time() < fin:
    time.sleep(.1)
print("reprise", len(tours) > 1 and tours[1] - repare[0] < 6)""")
        self.assertIn("reprise True", r.stdout, r.stderr)

    @unittest.skipIf(os.name == "nt", "Windows refuse de remplacer un fichier ouvert")
    def test_journal_remplace_juste_apres_l_ouverture(self):
        """Un autre programme répare le journal entre l'ouverture et le premier tour : il ne faut pas écrire dans l'ancien."""
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        (self.dossier / "b.txt").write_text("b", encoding="utf-8")
        r = self.lancer(code=f"""import rembobine as R, argparse, os, shutil, threading, time
a = argparse.Namespace(dossiers=[{str(self.dossier)!r}], fond=False)
def tourner():
    db = R.ouvrir()
    shutil.copyfile(R.DEPOT / "journal.db", R.DEPOT / "neuf")
    os.replace(R.DEPOT / "neuf", R.DEPOT / "journal.db")
    R.cmd_surveiller(db, a)
threading.Thread(target=tourner, daemon=True).start()
time.sleep(5)""")
        self.assertIn("b.txt", self.etat(), r.stdout + r.stderr)

    def test_icone_de_l_onglet(self):
        """Sans icône, Safari affiche le « 1 » de 127.0.0.1."""
        r = self.lancer(code="""import rembobine as R, struct, threading, urllib.request as u, re
s = R.Serveur(("127.0.0.1", 0), R.Page)
threading.Thread(target=s.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{s.server_port}"
page = u.urlopen(base + "/", timeout=10).read().decode()
for lien in [*re.findall('<link rel="[a-z-]*icon"[^>]* href="([^"]+)"', page), "/favicon.ico"]:
    x = u.urlopen(base + lien, timeout=10)
    b = x.read()
    print(lien, x.headers["Content-Type"], b[:8] == bytes([137, 80, 78, 71, 13, 10, 26, 10]), b[-8:-4] == b"IEND", struct.unpack(">II", b[16:24]))
s.shutdown()""")
        self.assertEqual(r.stdout.splitlines(), [f"{x} image/png True True (128, 128)" for x in ("/icone.png", "/icone.png", "/favicon.ico")], r.stderr)

    def test_page_fermee_avant_la_reponse(self):
        """La page se ferme pendant la réponse : pas d'erreur dans le journal de l'application."""
        r = self.lancer(code=f"""import rembobine as R
class Coupee:
    def write(self, b): raise BrokenPipeError(32, "Broken pipe")
    def flush(self): pass
h = R.Page.__new__(R.Page)
h.wfile, h.request_version, h.requestline, h.close_connection = Coupee(), "HTTP/1.1", "GET / HTTP/1.1", False
h.repondre(200, {{"a": 1}})
print("ferme", h.close_connection)""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ferme True", r.stdout)

    def test_plusieurs_programmes_reparent_ensemble(self):
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        self.lancer(code="import rembobine as R; db = R.ouvrir(); R.sauver_journal(db); db.close()")
        j = self.depot / "journal.db"
        j.write_bytes(b"\xa5" * j.stat().st_size)
        ps = [subprocess.Popen([sys.executable, str(PROGRAMME), "liste"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
              for _ in range(6)]
        sorties = [p.communicate(timeout=60)[0].decode("utf-8") for p in ps]
        self.assertEqual([p.returncode for p in ps], [0] * 6, sorties)
        self.assertEqual(len(list(self.depot.glob("journal.db.abime-*"))), 1, "réparé une seule fois")
        self.assertIn("a.txt", self.etat())

    def perdre_le_journal(self, comment):
        """rapport.txt et notes/idee.txt sont supprimés, puis le journal est perdu, sans sauvegarde."""
        (self.dossier / "notes").mkdir()
        (self.dossier / "rapport.txt").write_text("rapport perdu", encoding="utf-8")
        (self.dossier / "notes" / "idee.txt").write_text("idée perdue", encoding="utf-8")
        for i in range(30):
            (self.dossier / f"reste {i}.txt").write_text(str(i), encoding="utf-8")
        reste = [f"reste {i}.txt" for i in range(30)]
        self.observer("rapport.txt", "notes/idee.txt", *reste)
        (self.dossier / "rapport.txt").unlink()
        (self.dossier / "notes" / "idee.txt").unlink()
        self.observer(*reste)
        (self.depot / "journal.sauve").unlink(missing_ok=True)
        j = self.depot / "journal.db"
        if comment == "une page":
            c = sqlite3.connect(j)
            page = c.execute("PRAGMA page_size").fetchone()[0]
            n = c.execute("SELECT rootpage FROM sqlite_master WHERE name='sessions'").fetchone()[0]
            c.close()
            with open(j, "r+b") as f:
                f.seek((n - 1) * page)
                f.write(b"\xa5" * page)
        else:
            j.write_bytes(b"\xa5" * j.stat().st_size)

    def test_retrouver_avec_le_nom(self):
        self.perdre_le_journal("une page")
        r = self.lancer("liste")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("abîmé", self.lancer(code="import rembobine as R; db = R.ouvrir(); R.reparer(); print('abîmé' if list(R.DEPOT.glob('*.abime-*')) else 'non')").stdout)
        r = self.lancer("retrouver")
        self.assertIn("rapport.txt", r.stdout, r.stdout + r.stderr)
        self.assertIn("notes/idee.txt", r.stdout)
        vers = self.base / "retrouvé"
        (vers / "notes").mkdir(parents=True)
        (vers / "rapport.txt").write_text("à ne pas remplacer", encoding="utf-8")
        for _ in range(2):                                  # la deuxième fois ne crée pas de doublon
            r = self.lancer("retrouver", "--vers", str(vers))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((vers / "rapport.txt").read_text(encoding="utf-8"), "à ne pas remplacer")
        self.assertEqual((vers / "rapport (2).txt").read_text(encoding="utf-8"), "rapport perdu")
        self.assertEqual((vers / "notes" / "idee.txt").read_text(encoding="utf-8"), "idée perdue")
        self.assertFalse((vers / "rapport (3).txt").exists())

    def test_retrouver_sans_le_nom(self):
        self.perdre_le_journal("tout")
        self.lancer("liste")
        vers = self.base / "retrouvé"
        r = self.lancer("retrouver", "--vers", str(vers))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        contenus = {f.read_text(encoding="utf-8") for f in vers.iterdir() if f.suffix == ".txt"}
        self.assertLessEqual({"rapport perdu", "idée perdue"}, contenus)

    def test_retrouver_ne_sort_jamais_du_dossier(self):
        """Un journal abîmé peut contenir n'importe quel chemin."""
        r = self.lancer(code=f"""
import rembobine as R
db = R.ouvrir()
h = R.ranger(b"piege")
for c in ("../dehors.txt", "/tmp/dehors-rembobine.txt", "a/../../dehors.txt"):
    v, n, rates = R.sortir_copies([{{"hash": h, "quand": 0, "chemin": c, "type": ".txt"}}], {str(self.base / "vers")!r})
    print(n, rates)
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.base / "dehors.txt").exists())
        self.assertFalse(Path("/tmp/dehors-rembobine.txt").exists())

    def test_erreur_normale_juste_apres_une_reparation(self):
        (self.dossier / "a.txt").write_text("a", encoding="utf-8")
        self.observer("a.txt")
        self.lancer(code="import rembobine as R; db = R.ouvrir(); R.sauver_journal(db); db.close()")
        c = sqlite3.connect(self.depot / "journal.db")
        page = c.execute("PRAGMA page_size").fetchone()[0]
        n = c.execute("SELECT rootpage FROM sqlite_master WHERE name='dossiers'").fetchone()[0]
        c.close()
        with open(self.depot / "journal.db", "r+b") as f:
            f.seek((n - 1) * page)
            f.write(b"\xa5" * page)
        r = self.lancer("versions", str(self.dossier), "n'existe pas.txt")
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Erreur", r.stdout)

    def test_oublier_un_secret_que_le_journal_ne_connait_plus(self):
        self.perdre_le_journal("une page")
        self.lancer("liste")
        import hashlib
        h = hashlib.sha256(b"rapport perdu").hexdigest()
        self.assertTrue(self.copie(h).exists())
        r = self.lancer("oublier", str(self.dossier), "rapport.txt", "--oui")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.copie(h).exists())

    def test_reprendre_garde_les_copies_mises_de_cote(self):
        double = self.base / "disque" / "Rembobine-double"
        (self.dossier / "a.txt").write_text("dans le double", encoding="utf-8")
        self.observer("a.txt")
        self.lancer(code=f"""
import rembobine as R, shutil
from pathlib import Path
db = R.ouvrir(); db.close()
d = Path({str(double)!r}); d.mkdir(parents=True)
shutil.copytree(R.DEPOT / "objets", d / "objets"); shutil.copyfile(R.DEPOT / "journal.db", d / "journal.db")
""")
        (self.dossier / "b.txt").write_text("arrivé après le double", encoding="utf-8")
        self.observer("a.txt", "b.txt")
        (self.dossier / "b.txt").unlink()
        self.observer("a.txt")
        avant = self.objets()
        self.assertEqual(len(avant), 2)
        (self.depot / "journal.db").write_bytes(b"n'importe quoi" * 500)
        for n in ("journal.sauve", "journal.db-wal", "journal.db-shm"):
            (self.depot / n).unlink(missing_ok=True)
        r = self.lancer("reprendre", str(double.parent))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.lancer(code="import rembobine as R; db = R.ouvrir(); R.ramasser(db); db.close()")
        self.assertEqual(self.objets(), avant)

    def test_oublier_un_secret(self):
        """Un .env est copié comme le reste ; « oublier » efface vraiment ses copies."""
        (self.dossier / ".env").write_text("CLE=secret-de-test", encoding="utf-8")
        self.observer(".env")
        h = self.etat()[".env"]
        self.assertTrue(self.copie(h).exists())
        (self.dossier / ".env").unlink()
        self.observer()
        r = self.lancer("oublier", str(self.dossier), ".env", "--oui")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.copie(h).exists())

    def test_oublier_un_secret_mis_de_cote(self):
        """Après une réparation, « oublier » doit encore pouvoir effacer un secret."""
        (self.dossier / ".env").write_text("CLE=secret-de-test", encoding="utf-8")
        self.observer(".env")
        h = self.etat()[".env"]
        (self.depot / "journal.sauve").unlink(missing_ok=True)
        for reste in ("journal.db-wal", "journal.db-shm"):
            (self.depot / reste).unlink(missing_ok=True)
        (self.depot / "journal.db").write_bytes(b"n'importe quoi" * 500)
        self.lancer("liste")
        self.observer(".env")                       # revu dans le dossier : le journal le connaît de nouveau
        (self.dossier / ".env").unlink()
        self.observer()
        self.lancer("oublier", str(self.dossier), ".env", "--oui")
        self.assertFalse(self.copie(h).exists())

    @unittest.skipIf(os.name == "nt", "les droits Windows fonctionnent autrement")
    def test_depot_reserve_a_mon_compte(self):
        self.lancer("liste")
        self.assertEqual(stat.S_IMODE(self.depot.stat().st_mode), 0o700)


FRANCAIS = re.compile(r"[éèàêçôîœ]|\b(le|la|les|des|une|du|dans|pour|avec|est|sont|pas|fichiers?|dossiers?|copies? que|bilan|disque|"
                      r"sans|cette|depuis|rien|aucune?)\b", re.I)


class Anglais(unittest.TestCase):
    """Chaque texte du dictionnaire, rempli avec de vraies valeurs, doit sortir en anglais au complet."""

    def test_aucune_phrase_a_moitie_traduite(self):
        os.environ.update(REMBOBINE_LANGUE="en", REMBOBINE_DEPOT=tempfile.mkdtemp())
        sys.path.insert(0, str(PROGRAMME.parent))
        import rembobine as R
        self.assertEqual([k for k in R.TEXTES if k != k.strip()], [], "une clé entourée d'espaces n'est jamais reconnue")
        mauvais = []
        for fr in R.TEXTES:
            if fr == R.TEXTES[fr]:
                continue
            x = re.sub(r"\{(\w+~?)\}", lambda m: "7" if m[1] in ("k", "n", "s", "h", "v") else "x7.txt", fr)
            for avant in ("", "  ", "\n"):
                y = R.tr(avant + x)
                if FRANCAIS.search(re.sub(r"\b(commencer|verifier|corriger|permis|tache)\b=?", "", y)):
                    mauvais.append((x, y))
                    break
        self.assertEqual(mauvais, [])


class Assemblage(unittest.TestCase):
    def test_le_fichier_vient_des_sources(self):
        r = subprocess.run([sys.executable, str(PROGRAMME.parent / "assembler.py"), "--verifier"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
