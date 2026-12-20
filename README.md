# Crosshair Picker for Xero

Pick, colour and fine-tune the crosshair of every weapon in **Xero**, check it on your own game
screenshots at the real size, and save it straight into the game, with one click and with Undo.

- A crosshair for every weapon, from all images in your `crosshairs` folder
- One colour palette, Glow **Soft · Strong · Max** (a tight neon glow that keeps what's behind visible)
- Preview on real game screenshots, 1:1 as the game draws it at your resolution
- Size, edge and line thickness under *Fine-tune*
- Loadouts: save how all weapons look and switch back with one click
- Every change can be undone; the original `crosshairs.xml` is kept as `crosshairs.xml.orig`

## Install (players)

1. Download **`Crosshair-Picker-<version>.zip`** from the [Releases](../../releases) page (on the right).
2. Unzip it anywhere you like, e.g. `Documents\Crosshair Picker`. (`Program Files` works too, but needs
   admin rights to unzip and for every update; a folder of your own is simpler.)
3. Start **`Crosshair Picker.exe`**.
4. The first time, pick your **Xero folder**: the one that has the folders `xml` and `crosshairs` in it.
   That's all. The picker remembers it and finds `xml\crosshairs.xml` by itself.
   (Picked the wrong folder? ⚙ Settings → *Xero folder* → *Change…*, then start the picker again.)

Windows may warn the first time ("Windows protected your PC") because the app isn't signed:
click *More info* → *Run anyway*.
It needs nothing else installed (no Python). It uses the WebView2 runtime that Windows 10/11 already has,
or an Edge window if that's missing.

### Crosshair pack (optional)

The release also has **`Xero-Crosshairs.zip`**: a set of ready-made crosshairs (sharp versions for
1440p and new designs). Unzip it into your Xero folder; the pictures land in `crosshairs` and show up
in the picker at once, sorted into Dots, Crosses, Circles and Other. Files with the same name are replaced.

## Use

1. Pick a weapon on the left (*All weapons* changes every weapon in your list at once; Ctrl+click picks some).
2. Move over a crosshair to see it on your screenshots, click it to use it.
3. Pick a colour and a glow, and *Fine-tune* size, edge and line if you like.
4. Reload in the game: **F11**, type `reload crosshairs`, **Enter**, **F11**.
   Next time **↑** brings the command back: **F11 · ↑ · Enter · F11**.

More:

- **Your weapon list:** drag weapons to reorder them, or use the arrow that shows on hover: ↓ folds a weapon away
  under *Other weapons*, ↑ brings it back up (keyboard: Alt+↑ / Alt+↓).
- **Your own crosshairs:** put PNG files into the game's `crosshairs` folder; they show up right away.
- **Remove a crosshair:** right-click its tile, then *Remove?*. It moves to `crosshairs\_removed`, and Undo brings it back.
- **Own preview picture:** the picture button at the top right (a game screenshot works best).
- **Go back to the game's original:** copy `xml\crosshairs.xml.orig` over `xml\crosshairs.xml`.

What the picker writes: `xml\crosshairs.xml` (and its backups next to it), the colour variants
`crosshairs\gen_*.png` it makes, and `crosshair_picker.json` (your settings) in the Xero folder.
It never touches anything else of the game.

## For developers

The picker is one Python file (`crosshair_picker.pyw`, a small local web server with Pillow and numpy)
and one page (`crosshair_picker.html`), shown in a pywebview (WebView2) window.

```
python crosshair_picker.pyw        # run from source (needs Python 3.12, Pillow, numpy; pywebview optional)
python crosshair_picker_test.py    # the tests (headless Edge; run them in a Xero folder: they use its files)
python build_app.py                # your own app: ~\Apps\CrosshairPicker\app, reads the picker from this folder
python build_app.py --share        # the zip for other players: ~\Apps\CrosshairPicker\share
```

### Releasing a new version

Commit and push as usual. To publish a version for players, push a tag:

```
git tag v1.1.0
git push origin v1.1.0
```

GitHub Actions (`.github/workflows/release.yml`) then builds the app on Windows and attaches
`Crosshair-Picker-v1.1.0.zip` to a new release. Players only ever download that zip.

The repository holds the picker's files only; `.gitignore` lets nothing else in (this folder is also
the game's folder, with screenshots and settings that stay private).

## License

MIT, see [LICENSE](LICENSE). Xero and its game files belong to their makers; this is a fan-made tool.

---

**Kurz auf Deutsch:** Zip von *Releases* herunterladen, in einen eigenen Ordner entpacken (z. B. Dokumente),
`Crosshair Picker.exe` starten (Windows-Warnung: *Weitere Informationen* → *Trotzdem ausführen*),
beim ersten Start den Xero-Ordner wählen. Nach einer Änderung im Spiel neu laden:
F11 · `reload crosshairs` · Enter · F11 (später reicht ↑ statt dem Tippen).
Optional: `Xero-Crosshairs.zip` in den Xero-Ordner entpacken, dann gibt es mehr Crosshairs zur Auswahl.
