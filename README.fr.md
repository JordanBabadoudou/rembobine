# Rembobine

**Vois ce qu'une IA, ou toi, a changé dans tes fichiers. Annule seulement ce que tu ne voulais pas.**

[English version](README.md)

![Historique](images/historique-fr.png)

Je supprimais souvent des choses par accident, et je laissais des IA modifier mes documents sans être sûr de ce qu'elles avaient touché. Rembobine surveille les dossiers que tu choisis et garde une copie de chaque version qu'il voit.

C'est un seul fichier Python. Pas de compte, rien d'autre à installer, rien n'est envoyé nulle part.

## Ce qu'il fait

- **Il ramène les fichiers supprimés**, un par un, ou tout un dossier comme il était à 14 h 31.
- **Il explique les changements en mots simples** : « Loyer passe de 1200 à 1240 », pour Excel, Word et les fichiers texte.
- **Il annule un seul changement** et garde le reste du fichier.
- **Il vérifie les IA.** L'IA dit d'avance ce qu'elle va toucher, à la cellule ou au paragraphe près. Rembobine compare avec ce qui a vraiment changé, et peut remettre seulement ce qui dépasse.
- **La répétition.** L'IA travaille sur une copie. Tes fichiers changent quand tu acceptes.
- **Il te prévient** quand 20 fichiers ou plus disparaissent d'un coup.

![Contrôle des IA](images/controle-fr.png)

## L'essayer

Il faut Python 3.9 ou plus récent. Sur un Mac, macOS propose de l'installer la première fois que tu tapes `python3`.

```sh
curl -fLO https://github.com/JordanBabadoudou/rembobine/releases/latest/download/rembobine.py
python3 rembobine.py
```

Une page s'ouvre dans ton navigateur. Ajoute un dossier, et c'est tout.

Commence par un dossier sans importance, le temps de t'y habituer.

Sur un serveur, ou sans fenêtre :

```sh
python3 rembobine.py surveiller DOSSIER
python3 rembobine.py supprimes
python3 rembobine.py --help
```

## Brancher une IA

Réglages > Tes IA. Un clic pour l'application Claude, Claude Code, Codex et Cursor. Les autres IA qui acceptent MCP peuvent utiliser le réglage à copier.

Claude Code et Codex peuvent être arrêtés *avant* de toucher à un dossier protégé. Les autres, non : Rembobine signale le changement après coup et te laisse le remettre.

## Ce qu'il ne fait pas

À lire avant de compter dessus.

- **Ce n'est pas une sauvegarde.** Par défaut, les copies restent sur le même disque. S'il lâche, elles partent avec lui. Les réglages permettent de choisir un deuxième disque.
- **Les copies ne sont pas chiffrées, et les mots de passe sont copiés aussi.** Un fichier `.env` ou une clé privée dans un dossier surveillé est gardé comme les autres, 90 jours par défaut, même après sa suppression. Le dossier `~/.rembobine` est réservé à ton compte, mais les programmes que tu lances y ont accès aussi. Ne surveille pas un dossier qui contient des secrets. Pour effacer l'historique d'un fichier supprimé : `python3 rembobine.py oublier DOSSIER .env`.
- **Un journal abîmé peut perdre des noms.** Le journal est vérifié et sauvegardé chaque heure. S'il casse, Rembobine le répare et garde 30 jours les copies qu'il ne connaît plus : `python3 rembobine.py retrouver` les liste, avec leur nom s'il se lit encore.
- **Il connaît seulement ce qu'il a vu.** Un fichier supprimé avant qu'il surveille est perdu. Deux enregistrements très rapprochés peuvent n'en faire qu'un.
- Les PDF, photos et vidéos sont gardés et ramenés, mais leur contenu n'est pas comparé.
- Un changement de mise en forme seule dans Word ou Excel (une couleur, une police) n'est pas décrit.
- **Windows n'a pas encore servi pour de vrai.** Les tests automatiques passent sur Linux, macOS et Windows, mais l'usage réel se fait sur un seul Mac.
- Une IA que tu n'as pas branchée est vue comme un changement ordinaire, sans son nom.

## Tes données

Tout est dans `~/.rembobine`. La page n'est accessible que depuis ton ordinateur, avec une clé qui change à chaque lancement. Rembobine contacte GitHub seulement quand tu appuies sur « Chercher » pour une mise à jour, et il vérifie le fichier avant de l'installer.

Pour l'enlever : désactive « Au démarrage » et débranche tes IA dans les réglages, quitte, puis supprime `~/.rembobine` et `Rembobine.app`. L'historique part avec.

## Un problème ?

Ouvre une « issue » avec le numéro de version (Réglages > Mise à jour). N'y joins ni tes documents ni `~/.rembobine` : ce dossier contient des copies de tes fichiers.

## Modifier le code

`rembobine.py` est assemblé à partir des morceaux de `source/`. Change ces morceaux, puis :

```sh
python3 assembler.py
python3 -m unittest discover tests
```

Les tests commencent par les pannes : arrêt en pleine copie, journal abîmé, disque plein.

## Publier une version

1. Augmente `VERSION` dans `source/00_entete.py`, puis lance `python3 assembler.py` et les tests.
2. Pousse sur `main` et attends que les tests passent sur Linux, macOS et Windows.
3. Publie, avec le même numéro que `VERSION` (ici 28) :

```sh
gh release create v28 rembobine.py --target main --title "Rembobine 28" --generate-notes
```

Le bouton « Chercher » a besoin d'un nom de la forme `v28` et d'un fichier joint nommé `rembobine.py`.

## Licence

MIT. Les polices intégrées, Gabarito et Figtree, sont sous SIL Open Font License : voir [licences](licences).
