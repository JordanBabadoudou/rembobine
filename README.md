# Rembobine

**See what an AI, or you, changed in your files. Undo just the part you didn't want.**

[Version française](README.fr.md)

![History](images/historique-en.png)

I kept deleting things by accident, and I was letting AIs edit my documents without being sure what they had touched. Rembobine watches the folders you choose and keeps a copy of every version it sees.

It is one Python file. No account, no dependency, nothing sent anywhere.

## What it does

- **Brings back deleted files**, one by one or a whole folder as it was at 2:31 pm.
- **Shows changes in plain words**: "Rent goes from 1200 to 1240", for Excel, Word and text files.
- **Undoes one change** and keeps the rest of the file.
- **Checks AIs.** The AI says beforehand what it will touch, down to the cell or paragraph. Rembobine compares that with what really changed, and can put back only the excess.
- **Rehearsal.** The AI works on a copy. Your files change when you accept.
- **Warns you** when 20 files or more disappear at once.

![AI check](images/controle-en.png)

## Try it

You need Python 3.9 or newer. On a Mac, macOS offers to install it the first time you type `python3`.

```sh
curl -fLO https://github.com/JordanBabadoudou/rembobine/releases/latest/download/rembobine.py
python3 rembobine.py
```

A page opens in your browser. Add a folder, and that's it.

Start with a folder that doesn't matter much, and get used to it there.

On a server, or without a window:

```sh
python3 rembobine.py watch FOLDER
python3 rembobine.py deleted
python3 rembobine.py --help
```

## Connect an AI

Settings > Your AIs. One click for the Claude app, Claude Code, Codex and Cursor. Others that support MCP can use the copied setting.

Claude Code and Codex can be stopped *before* they touch a protected folder. The others can't: Rembobine flags the change afterwards and lets you put it back.

## What it does not do

Please read this before relying on it.

- **It is not a backup.** By default, copies stay on the same disk. If the disk dies, they die with it. Settings let you choose a second disk.
- **Copies are not encrypted, and passwords are copied too.** A `.env` file or a private key in a watched folder is kept like any other file, 90 days by default, even after you delete it. The folder `~/.rembobine` is readable by your account only, but so is any program you run. Don't watch folders that hold secrets. To erase the history of a deleted file: `python3 rembobine.py forget FOLDER .env`.
- **A damaged journal can lose names.** The journal is checked and saved every hour. If it breaks, Rembobine repairs it and keeps the copies it no longer knows for 30 days: `python3 rembobine.py salvage` lists them, with their names when they can still be read.
- **It only knows what it saw.** A file deleted before Rembobine was watching can't be recovered. Two very quick saves in a row may show up as one.
- PDF, photos and videos are kept and restored, but their contents aren't compared.
- Formatting-only changes in Word or Excel (a colour, a font) aren't described.
- **Windows hasn't seen real use yet.** The automated tests pass on Linux, macOS and Windows, but only one Mac runs the real thing.
- An AI you haven't connected is seen as an ordinary change, without its name.

## Your data

Everything lives in `~/.rembobine`. The page is only reachable from your computer, with a key that changes at each launch. Rembobine contacts GitHub only when you press "Check" for an update, and it verifies the file before installing it.

To remove it: turn off "At startup" and disconnect your AIs in Settings, quit, then delete `~/.rembobine` and `Rembobine.app`. The history goes with it.

## Found a problem?

Open an issue with the version number (Settings > Update). Don't attach your own documents or `~/.rembobine`: it holds copies of your files.

## Change the code

`rembobine.py` is assembled from the pieces in `source/`. Edit those, then:

```sh
python3 assembler.py
python3 -m unittest discover tests
```

The tests start with failures: killed in the middle of a copy, damaged journal, full disk. The code and its comments are in French.

## Publish a version

1. Increase `VERSION` in `source/00_entete.py`, then run `python3 assembler.py` and the tests.
2. Push to `main` and wait for the tests to pass on Linux, macOS and Windows.
3. Publish, with the same number as `VERSION` (28 here):

```sh
gh release create v28 rembobine.py --target main --title "Rembobine 28" --generate-notes
```

The "Check" button needs a tag like `v28` and an attached file named `rembobine.py`.

## Licence

MIT. The embedded fonts, Gabarito and Figtree, are under the SIL Open Font License: see [licences](licences).
