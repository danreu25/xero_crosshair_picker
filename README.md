# Crosshair Picker for Xero

Pick, colour and preview the crosshair of every weapon in Xero.

## Get started

1. Download `Crosshair-Picker-<version>.zip` from [Releases](../../releases) and unzip it (e.g. to Documents).
2. Start `Crosshair Picker.exe` (Windows warning: *More info* → *Run anyway*).
3. Pick your Xero folder once.
4. Pick a weapon, click a crosshair.
5. In game: **F11** → `reload crosshairs` → **Enter** → **F11**.

More crosshairs: unzip `Xero-Crosshairs.zip` (also in Releases) into your Xero folder.

## Developers

```
python crosshair_picker.pyw       # run from source (Python 3.12, Pillow, numpy, pywebview)
python crosshair_picker_test.py   # tests (headless Edge)
python build_app.py --share       # build the zip for players
```

New release: `git tag v1.2.0 && git push origin v1.2.0`. GitHub Actions builds the zip.

## License

MIT, see [LICENSE](LICENSE). Fan-made tool; Xero belongs to its makers.
