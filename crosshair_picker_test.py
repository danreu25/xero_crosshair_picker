"""Fixed test series for crosshair_picker.pyw.

    python crosshair_picker_test.py                      everything
    python crosshair_picker_test.py start rendering      only these parts (see main); each has its own copy, so parts can run at once

Without a Xero folder around it (GitHub, or CROSSHAIR_TEST_SAMPLE=1) it makes a small one up. The parts that
run there are in .github/workflows/release.yml; "page" needs your own crosshairs.

Works on copies of your files in a temporary folder; your XML, settings and crosshairs stay untouched.
Never opens a visible window: the page is checked in an invisible (headless) Edge, and no hotkeys
are registered. The picture checks compare against your own game screenshots, which are the
truth for what the game shows.
"""
import base64
import importlib.util
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
EDGE = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
SAMPLE = os.environ.get("CROSSHAIR_TEST_SAMPLE") == "1" or not (HERE / "xml" / "crosshairs.xml").is_file()
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))  # an empty list is a failure too
    print(f"  {'OK    ' if ok else 'FEHLER'} {name}" + (f"  ({detail})" if detail else ""), flush=True)


def load_picker(tmp):
    spec = importlib.util.spec_from_file_location("picker_under_test", HERE / "crosshair_picker.pyw")
    cp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp)
    cp.XML, cp.BACKUP, cp.SETTINGS = tmp / "xml" / "crosshairs.xml", tmp / "xml" / "crosshairs.xml.bak", tmp / "crosshair_picker.json"
    cp.ORIGINAL = tmp / "xml" / "crosshairs.xml.orig"
    cp.IMG_DIR = tmp / "crosshairs"
    if SAMPLE:
        cp.SHOT_DIR = tmp / "screenshots"
    cp.DATA_DIR = tmp / "data"
    cp.BG_DIR, cp.GAME_FILE = tmp / "data" / "backgrounds", tmp / "data" / "game_folder.txt"
    # every path the picker writes to must be in the copy: a new one that is missing here would hit the real game folder
    writes = [v for k, v in vars(cp).items() if isinstance(v, Path) and k.isupper() and str(v).startswith(str(HERE))]
    assert not [w for w in writes if w.name != "screenshots" and w.suffix not in (".html", ".ico", ".pyw") and w != HERE],         f"Pfade zeigen noch in den echten Spielordner: {writes}"
    return cp


def copy_files():
    tmp = Path(tempfile.mkdtemp(prefix="crosshair_picker_test_"))
    # XML and settings first: a running picker writes the picture before the XML, so every file the
    # copied XML names is already there when the folder is copied, even if you click in between.
    (tmp / "xml").mkdir()
    if SAMPLE:
        sample_game(tmp)
        draw_own(tmp / "crosshairs")
        return tmp
    shutil.copy(HERE / "xml" / "crosshairs.xml", tmp / "xml" / "crosshairs.xml")
    if (HERE / "crosshair_picker.json").exists():
        shutil.copy(HERE / "crosshair_picker.json", tmp / "crosshair_picker.json")
        # the checks colour and resize your weapons' crosshairs, which a GIF doesn't allow: a still one instead
        made = json.loads((HERE / "crosshair_picker.json").read_text(encoding="utf-8")).get("generated", {})
        text = (tmp / "xml" / "crosshairs.xml").read_bytes().decode("utf-8")
        for name in {n for n, r in made.items() if r.get("base", "").lower().endswith(".gif")} | {p.name for p in (HERE / "crosshairs").glob("*.gif")}:
            text = text.replace(f'path="{name}"', 'path="maxz_white.png"')
        (tmp / "xml" / "crosshairs.xml").write_bytes(text.encode("utf-8"))
    shutil.copytree(HERE / "crosshairs", tmp / "crosshairs", ignore=shutil.ignore_patterns("_duplicates"))
    draw_own(tmp / "crosshairs")
    return tmp


def sample_game(tmp):
    """A small Xero folder: a few weapons, the crosshairs the checks name, and two screenshots."""
    from PIL import Image, ImageDraw
    singles = ["2000001", "2010001", "2010002", "2010006", "2010007", "2010008", "2010015", "2010024", "2030001"]
    (tmp / "xml" / "crosshairs.xml").write_text('<?xml version="1.0" encoding="utf-8"?>\n<crosshairs>\n'
        + "".join(f'  <crosshair id="{cid}" path="maxz_white.png" />\n' for cid in singles)
        + '  <crosshair id="2010004">\n    <primary path="1dot.png" />\n    <secondary path="1dot.png" />\n  </crosshair>\n</crosshairs>\n', encoding="utf-8")
    (tmp / "crosshair_picker.json").write_text("{}", encoding="utf-8")
    for name in ("crosshairs", "screenshots"):
        (tmp / name).mkdir()
    white = (255, 255, 255, 255)
    cross = [(86, 60, 93, 79), (86, 100, 93, 119), (60, 86, 79, 93), (100, 86, 119, 93)]
    for name, draw in {
            "circle1.dds": lambda d: [d.ellipse((57, 57, 122, 122), outline=(0, 0, 0, 255), width=10), d.ellipse((60, 60, 119, 119), outline=white, width=4)],
            "1dot.png": lambda d: d.ellipse((85, 85, 94, 94), fill=white),
            "maxz_white.png": lambda d: [d.rectangle(b, fill=white) for b in cross],
            "crosshair_wo_middle.png": lambda d: [d.rectangle(b, fill=white) for b in cross[2:]]}.items():
        im = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
        draw(ImageDraw.Draw(im))
        im.save(tmp / "crosshairs" / name)
    for name, tone in (("S4_20250311_212519.jpg", (70, 80, 90)), ("S4_20240721_000614.jpg", (120, 110, 90))):
        Image.new("RGB", (2560, 1440), tone).save(tmp / "screenshots" / name)


def draw_own(folder):
    """Crosshairs the checks rely on, so that sorting out your collection never breaks a check."""
    from PIL import Image, ImageDraw
    white, rim = (255, 255, 255, 255), (0, 0, 0, 215)

    def save(name, boxes):  # boxes: (left, top, right, bottom) in a 120 px square, with a 1 px dark rim
        im = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for x0, y0, x1, y1 in boxes:
            d.rectangle((x0 - 1, y0 - 1, x1, y1), fill=rim)
        for x0, y0, x1, y1 in boxes:
            d.rectangle((x0, y0, x1 - 1, y1 - 1), fill=white)
        im.save(folder / name)

    save("test_gap_cross.png", [(59, 52, 61, 57), (59, 63, 61, 68), (52, 59, 57, 61), (63, 59, 68, 61)])
    save("test_corners.png", [b for x in (40, 70) for b in ((x, 38, x + 10, 40), (x, 80, x + 10, 82))] + [(59, 59, 61, 61)])
    save("test_t.png", [(50, 59, 57, 61), (63, 59, 70, 61), (59, 63, 61, 74), (59, 59, 61, 61)])
    moving = [Image.new("RGB", (180, 180), (0, 0, 0)) for _ in range(3)]
    for i, im in enumerate(moving):
        ImageDraw.Draw(im).rectangle((80 - 20 * i, 86, 100 + 20 * i, 94), fill=(255, 40, 40))
    moving[0].save(folder / "anim_moving_by_tester.gif", save_all=True, append_images=moving[1:], duration=100, loop=0, transparency=0, disposal=2)
    save("os_test.png", [(40, 50, 60, 54), (62, 66, 84, 70)])
    for fov, far in ((60, 30), (75, 24), (90, 18)):  # one design for three fields of view
        save(f"test_w_{fov}fov.png", [(59, 59, 61, 61), (56 - far, 58, 60 - far, 62), (60 + far, 58, 64 + far, 62)])


# ---------------------------------------------------------------- 1. writing files

def test_writing(cp, picker, which):
    with picker.lock:  # as the picker itself does: its own threads save settings too
        write_cases(cp, which)


def write_cases(cp, which):
    print("1. Schreiben (das Spiel liest bei F11 mit)")
    full = cp.read_xml()
    other = full.replace('path="', 'path="x', 1)
    cases = (
            ("XML: ein gleichzeitiger Leser sieht nie eine halbe Datei", cp.write_xml, lambda t: t in (full, other)),
            ("Einstellungen: dito", lambda t: cp.write_atomic(cp.SETTINGS, t), lambda t: t in (full, other)))
    for label, write, read_ok in [cases[i] for i in which]:
        stop, bad, reads = [False], [0], [0]
        target = cp.XML if write is cp.write_xml else cp.SETTINGS
        original = target.read_text(encoding="utf-8")
        write(full)  # the reader must only ever see one of the two texts

        def reader():
            while not stop[0]:
                try:
                    with open(target, encoding="utf-8", newline="") as f:
                        text = f.read()
                except (PermissionError, FileNotFoundError):
                    continue
                reads[0] += 1
                bad[0] += not read_ok(text)

        t = threading.Thread(target=reader)
        t.start()
        for i in range(300):
            write(full if i % 2 else other)
        stop[0] = True
        t.join()
        check(label, bad[0] == 0 and reads[0] > 0, f"{reads[0]} Lesungen, {bad[0]} kaputt")
        cp.write_atomic(target, original)

    if 0 not in which:
        return
    # the game holds the file open for a moment while it reads it
    holder = open(cp.XML, encoding="utf-8")
    threading.Timer(0.3, holder.close).start()
    start = time.time()
    cp.write_xml(other)
    waited = time.time() - start
    check("Schreiben wartet, bis ein Leser fertig ist, statt zu scheitern", cp.read_xml() == other, f"{waited:.2f}s gewartet")
    cp.write_xml(full)
    check("keine .tmp-Reste", not list(cp.XML.parent.glob("*.tmp")) and not list(cp.SETTINGS.parent.glob("*.tmp")))


# ---------------------------------------------------------------- 2. size, outline, glow

def visible_width(im, threshold=128):
    import numpy as np
    a = np.asarray(im.getchannel("A"))
    xs = np.nonzero((a >= threshold).any(axis=0))[0]
    return int(xs.max() - xs.min() + 1) if len(xs) else 0


def test_rendering(cp, picker):
    import numpy as np
    print("2. Größe, Outline, Glow (so wie das Spiel sie zeichnet)")
    side = picker.side
    check("Quadrat des Spiels = Bildschirmhöhe / 12", side == round(picker.game_height / 12), f"{picker.game_height}p -> {side} px")
    revo = "2010002|"
    widths = []
    for scale in (50, 100, 150):
        picker.apply([revo], base="circle1.dds", style={**cp.PLAIN, "colour": [255, 255, 255], "name": "white", "scale": scale})
        f = picker.rows[revo]["path"]
        im = cp.open_rgba(cp.IMG_DIR / f)
        widths.append(visible_width(cp.on_screen(im, side)))
        check(f"Größe {scale}%: Datei hat das Format des Spiel-Quadrats", im.size == (side, side), f"{im.size}")
    check("Größe ändert die Breite auf dem Bildschirm", widths[0] < widths[1] < widths[2], f"{widths} px")

    plain = visible_width(cp.on_screen(cp.open_rgba(cp.IMG_DIR / "circle1.dds"), side))
    picker.apply([revo], base="circle1.dds", style={**cp.PLAIN, **cp.LOOKS[0][1], "name": "pink glow"})
    glowed = visible_width(cp.open_rgba(cp.IMG_DIR / picker.rows[revo]["path"]), 200)
    check("Glow macht das Crosshair nicht kleiner", abs(glowed - plain) <= 2, f"{plain} -> {glowed} px")

    # glow tones: chosen apart from the colour; a white cross with a dark blue glow
    navy = dict(cp.GLOWS)["dark blue"]
    st = {**cp.PLAIN, "colour": [255, 255, 255], "name": "white", "glow": cp.GLOW_SIZE, "glow_colour": list(navy)}
    picker.apply([revo], base="circle1.dds", style=st)
    im = np.asarray(cp.open_rgba(cp.IMG_DIR / picker.rows[revo]["path"])).astype(int)
    halo = im[(im[..., 3] > 30) & (im[..., 3] < 200)]
    bluish = halo.size and float(np.mean(halo[:, 2] > halo[:, 0] + 60)) > 0.6
    check("Dunkelblauer Glow um ein weißes Crosshair", bool(bluish) and (im[(im[..., 3] > 250)][:, :3].min(axis=1) > 230).any(),
          f"{len(halo)} Glow-Pixel")
    check("Name nennt den Glow-Ton", "dark blue glow" in picker.display(picker.rows[revo]["path"]), picker.display(picker.rows[revo]["path"]))

    # Line slider: lines thicker/thinner by whole screen pixels, colour kept, still centred
    base = cp.on_screen(cp.open_rgba(cp.IMG_DIR / "test_corners.png"), side)
    def white_run(im, x):
        a = np.asarray(im).astype(int)
        col = a[:, x]
        return int(((col[:, 3] > 200) & (col[:, :3].min(axis=1) > 230)).sum())
    x = side // 2 - 15
    runs = [white_run(cp.render_style(base, {**cp.PLAIN, "colour": [255, 255, 255], "name": "white", "line": ln}), x) for ln in (-1, 0, 1, 2)]
    check("Line-Schieber: Linien um ganze Pixel dünner/dicker, weiß bleibt weiß", [r - runs[1] for r in runs] == [-2, 0, 2, 4],
          f"weiße Pixel in einer Spalte bei -1/0/+1/+2: {runs}")
    thick = np.asarray(cp.render_style(base, {**cp.PLAIN, "colour": [255, 40, 40], "name": "red", "line": 2}))[..., 3]
    ys, xs = np.nonzero(thick > 128)
    off = max(abs((xs.min() + xs.max()) / 2 - (side - 1) / 2), abs((ys.min() + ys.max()) / 2 - (side - 1) / 2))
    check("Line-Schieber hält das Crosshair mittig", off <= 0.5, f"{off} px")
    st0 = {k: v for k, v in cp.PLAIN.items() if k != "line"}
    check("Line 0 ändert keine Dateinamen", cp.gen_name("x.png", {**cp.PLAIN}) == cp.gen_name("x.png", st0))

    # Line and edge stop where the shape would change: gaps stay open, parts stay apart
    small = cp.on_screen(cp.open_rgba(cp.IMG_DIR / "test_gap_cross.png"), side)
    check("Line endet bei kleinen Kreuzen, bevor die Lücke zugeht", cp.line_range(small, 100) == (-1, 1)
          and cp.line_range(small, 65) == (0, 0), f"{cp.line_range(small, 100)} / 65%: {cp.line_range(small, 65)}")
    check("große Formen behalten den ganzen Line-Bereich",
          cp.line_range(cp.on_screen(cp.open_rgba(cp.IMG_DIR / "circle1.dds"), side), 100) == (-1, cp.LINE_MAX))
    fitted = picker.fit_style("test_gap_cross.png", {**cp.PLAIN, "line": 4, "outline": 3, "scale": 100})
    check("zu dicke Line/Edge werden auf die Grenze gesetzt", fitted["line"] == 1 and fitted["outline"] == cp.OUTLINE_MAX, f"{fitted}")

    # a base redrawn after its colour file was made: using that colour again makes the file anew
    from PIL import Image
    st = {**cp.PLAIN, "colour": [255, 255, 255], "name": "white"}
    made = picker.realise("test_t.png", st)
    old_bytes = (cp.IMG_DIR / made).read_bytes()
    time.sleep(0.05)
    im = cp.open_rgba(cp.IMG_DIR / "test_t.png")
    im.transpose(Image.FLIP_TOP_BOTTOM).save(cp.IMG_DIR / "test_t.png")
    again = picker.realise("test_t.png", st)
    check("neu gezeichnetes Grundbild: Farbvariante wird neu erzeugt", again == made and (cp.IMG_DIR / made).read_bytes() != old_bytes)

    for base in ("SmashWhite_60fov.png", "crosshair_wo_middleV2_rahmen.png"):
        if base not in picker.info:
            continue
        pics, rings = [], []
        for outline in range(cp.OUTLINE_MAX + 1):
            picker.apply([revo], base=base, style={**cp.PLAIN, "colour": [255, 255, 255], "name": "white", "outline": outline})
            pics.append(np.asarray(cp.open_rgba(cp.IMG_DIR / picker.rows[revo]["path"])))
        for a, b in zip(pics, pics[1:]):
            rings.append(int(((b[..., 3] > 0) & ~(a[..., 3] > 0)).any(axis=0).sum() > 0))
        all_differ = all(not np.array_equal(a, b) for i, a in enumerate(pics) for b in pics[i + 1:])
        # outline n grows the shape by n screen pixels on each side
        grow = [visible_width(Image_from(p), 1) - visible_width(Image_from(pics[0]), 1) for p in pics]
        check(f"Outline 0/1/2 sind verschieden ({base}, Bild {picker.info[base]['canvas']} px)", all_differ, f"Breite +{grow} px")
        check(f"Outline n = n Bildschirmpixel je Seite ({base})", grow == [2 * n for n in range(cp.OUTLINE_MAX + 1)], f"{grow}")

    style = {**cp.PLAIN, "colour": [255, 105, 180], "name": "pink", "outline": 1, "scale": 120}
    picker.apply([revo], base="crosshair_wo_middle.png", style=style)
    file_px = np.asarray(cp.open_rgba(cp.IMG_DIR / picker.rows[revo]["path"]))
    import io
    from PIL import Image
    shown = np.asarray(Image.open(io.BytesIO(picker.picture({"f": "crosshair_wo_middle.png", "s": json.dumps(style)}))).convert("RGBA"))
    check("Vorschau zeigt Pixel für Pixel die erzeugte Datei", file_px.shape == shown.shape and np.array_equal(file_px, shown))


def Image_from(arr):
    from PIL import Image
    return Image.fromarray(arr, "RGBA")


# ---------------------------------------------------------------- 3. preview vs. your screenshots

KNOWN = [("S4_20240717_232220.jpg", "melee.dds", 5), ("S4_20260829_192821.jpg", "melee.dds", 5),
         ("S4_20260825_000033.jpg", "crosss_wo_breit_white.png", 5), ("S4_20241231_210733.jpg", "_backup_vor_hd/cross_wo_middle_whitev2.png", 5),
         ("S4_20261002_220629.jpg", "1dot_small_pink_glow.png", 10)]


def pixel_error(cp, shot, name):
    """Mean colour difference (0-255) between the screenshot centre and the file drawn the way the picker previews it."""
    import numpy as np
    from PIL import Image
    with Image.open(HERE / "screenshots" / shot) as im:
        w, h = im.size
        r = 72
        crop = np.asarray(im.convert("RGB").crop((w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r)), dtype=np.float32)
    side = round(h / 12)
    t = np.asarray(cp.on_screen(cp.open_rgba(HERE / "crosshairs" / name), side).convert("RGBa"), dtype=np.float32)
    a = t[..., 3] / 255
    ys, xs = np.nonzero(a > 0.05)
    ys_s, xs_s = ys + r - side // 2, xs + r - side // 2
    top, bottom, left, right = ys_s.min() - 3, ys_s.max() + 3, xs_s.min() - 3, xs_s.max() + 3
    ring = np.concatenate([crop[top, left:right + 1], crop[bottom, left:right + 1], crop[top:bottom + 1, left], crop[top:bottom + 1, right]])
    bg = np.median(ring, axis=0)
    w8 = a[ys, xs, None]
    rendered = t[ys, xs, :3] + bg * (1 - w8)
    return float((np.abs(crop[ys_s, xs_s] - rendered) * w8).sum() / (w8.sum() * 3)), h


def test_against_game(cp):
    print("3. Vorschau gegen deine Screenshots (Crosshair in der Bildmitte eingebrannt)")
    import numpy as np
    from PIL import Image, ImageDraw
    off = []
    for size in (72, 90, 120, 144, 180, 240, 272):  # a diamond in the exact middle has to stay there
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        c, r = (size - 1) / 2, size // 4 - 0.5
        ImageDraw.Draw(im).polygon([(c, c - r), (c + r, c), (c, c + r), (c - r, c)], fill=(255, 255, 255, 255))
        im = Image.fromarray(np.maximum(np.asarray(im), np.asarray(im)[::-1, ::-1]), "RGBA")
        for way, side in ((cp.on_screen, 90), (cp.on_screen, 120), (cp.on_screen, 180), (cp.enlarge, 360)):
            a = np.asarray(way(im, side).getchannel("A"), dtype=np.float64)
            x, y = (a.sum(0) @ np.arange(side) / a.sum() - (side - 1) / 2), (a.sum(1) @ np.arange(side) / a.sum() - (side - 1) / 2)
            if max(abs(x), abs(y)) > 0.03:
                off.append(f"{way.__name__} {size}->{side}: {x:+.2f}/{y:+.2f}")
    check("die Mitte bleibt in jeder Größe genau die Mitte", not off, "; ".join(off[:4]))
    for shot, name, limit in KNOWN:
        if not (HERE / "screenshots" / shot).exists() or not (HERE / "crosshairs" / name).exists():
            print(f"  --     {shot}: nicht mehr da, übersprungen")
            continue
        err, h = pixel_error(cp, shot, name)
        check(f"{shot} ({h}p) {name}", err <= limit, f"Abweichung {err:.1f} von 255, erlaubt {limit}")


# ---------------------------------------------------------------- 4. cleanup and safety

def test_cleanup(cp, picker):
    print("4. Aufräumen")
    referenced = {p for _, _, p in cp.parse_slots(cp.read_xml())}
    missing_before = sorted(p for p in referenced if not (cp.IMG_DIR / p).exists())
    # kept as well: what the backups and the undo steps point to, so restoring them never loses a crosshair
    texts = [b.read_text(encoding="utf-8") for b in (cp.BACKUP, cp.ORIGINAL) if b.exists()]
    texts += [s for s in picker.undo_stack if isinstance(s, str)]
    needed = referenced | {p for t in texts for _, _, p in cp.parse_slots(t)}
    needed |= {p for rows in picker.settings.get("loadouts", {}).values() for p in rows.values()}  # saved loadouts keep theirs
    generated = [n for n in picker.settings["generated"] if (cp.IMG_DIR / n).exists()]
    picker.close()
    left = {p.name for p in cp.IMG_DIR.glob("gen_*")}
    wrong = [n for n in generated if (n in left) != (n in needed)]
    check("nur ungenutzte gen_-Dateien gelöscht (Sicherungen behalten ihre)", not wrong, f"{len(generated)} -> {len(left)}; falsch: {wrong[:3]}")
    check("Rezepte bleiben gespeichert (gelöschte Varianten lassen sich neu zeichnen)",
          all(n in picker.settings["generated"] for n in generated))
    missing = sorted(p for p in referenced if not (cp.IMG_DIR / p).exists())
    check("jede Datei aus der XML ist noch da", not missing, f"fehlt: {missing[:4]}; fehlte schon vorher: {missing_before[:4]}")
    check("Einstellungen lesbar", bool(json.loads(cp.SETTINGS.read_text(encoding="utf-8"))))


# ---------------------------------------------------------------- 5. the page in an invisible Edge

class DevTools:
    """Just enough WebSocket for the DevTools protocol."""

    def __init__(self, url):
        u = urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        self.id, self.errors = 0, []

    def _read(self, n):
        data = b""
        while len(data) < n:
            data += self.s.recv(n - len(data))
        return data

    def _recv(self):
        out = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7f
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            out += self._read(n)
            if b0 & 0x80:
                return json.loads(out.decode())

    def call(self, method, **params):
        self.id += 1
        data = json.dumps({"id": self.id, "method": method, "params": params}).encode()
        mask = os.urandom(4)
        n = len(data)
        head = b"\x81" + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                          else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while True:
            m = self._recv()
            if m.get("method") == "Runtime.exceptionThrown":
                self.errors.append(m["params"]["exceptionDetails"].get("exception", {}).get("description", "?")[:200])
            if m.get("id") == self.id:
                return m.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")


def test_page(cp, picker, tmp):
    print("5. Oberfläche (unsichtbarer Edge)")
    if not EDGE.exists():
        print("  --     Edge nicht gefunden, übersprungen")
        return
    server = cp.PickerServer(("127.0.0.1", 0), cp.Handler)
    server.picker = picker
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        cdp_port = s.getsockname()[1]
    edge = subprocess.Popen([str(EDGE), "--headless=new", "--disable-gpu", f"--remote-debugging-port={cdp_port}",
                             f"--user-data-dir={tmp / 'edge'}", "--no-first-run", "--force-device-scale-factor=1", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        page = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json") as r:
                    page = next((t for t in json.load(r) if t["type"] == "page"), None)
                if page:
                    break
            except OSError:
                time.sleep(0.2)
        dt = DevTools(page["webSocketDebuggerUrl"])
        dt.call("Runtime.enable")
        dt.call("Emulation.setDeviceMetricsOverride", width=1304, height=860, deviceScaleFactor=1, mobile=False)
        dt.call("Page.navigate", url=base + "/")
        for _ in range(60):
            if dt.js("typeof S !== 'undefined' && !!S && document.querySelectorAll('.t').length > 0"):
                break
            time.sleep(0.1)
        time.sleep(0.8)

        def click(selector, index=0):
            x, y = dt.js(f"(() => {{const b = document.querySelectorAll({json.dumps(selector)})[{index}].getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2];}})()")
            for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                dt.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="none" if kind == "mouseMoved" else "left", clickCount=1)
            time.sleep(0.4)

        xml = lambda: cp.read_xml()

        def caption_has(text, present=True, timeout=5):
            """Wait until the caption tooltip does (or does not) contain text: the first colour change
            redraws every tile, which can take a second or two."""
            end = time.time() + timeout
            while (text in dt.js("$('#caption').title")) != present and time.time() < end:
                time.sleep(0.1)
            return (text in dt.js("$('#caption').title")) == present
        check("Seite lädt, Kacheln da", dt.js("document.querySelectorAll('.t').length") > 0)
        click(".w", 0)
        before = xml()
        # the page scrolls to the weapon's crosshair: bring the tile to check into view first
        x, y = dt.js("(() => {const t = document.querySelectorAll('.t')[3]; t.scrollIntoView({block: 'center'}); const b = t.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2];})()")
        dt.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        time.sleep(0.4)
        check("Drüberfahren zeigt, ändert aber nichts", xml() == before and "click to use" in dt.js("$('#caption').title"))
        check("beim Prüfen: neu auf beiden Hintergründen, 'now' als kleines Feld", dt.js("document.querySelectorAll('#view .cell').length") == 2
              and dt.js("document.querySelectorAll('.nowchip').length") == 1, str(dt.js("document.querySelectorAll('#view .cell').length")))
        check("Größe in Bildschirm-Pixeln, neu gegen jetzt", any(w in dt.js("$('#caption').title") for w in ("px (now", "px on your screen, as now")), dt.js("$('#caption').title"))
        dt.call("Input.dispatchMouseEvent", type="mouseMoved", x=5, y=5)
        time.sleep(0.6)
        dt.js("window._copied = ''; Object.defineProperty(navigator, 'clipboard', {value: {writeText: async t => { window._copied = t; }}, configurable: true}); document.querySelector('#discord').click()")
        time.sleep(0.2)
        check("Klick auf den Discord-Namen kopiert ihn und sagt es", dt.js("window._copied") == "lumii3947" and dt.js("document.querySelector('#discord').textContent") == "copied")
        time.sleep(1.6)
        check("danach steht der Name wieder da", dt.js("document.querySelector('#discord').textContent") == "lumii3947")
        check("ohne Prüfen: nur jetzt, zwei Hintergründe (2 Felder)", dt.js("document.querySelectorAll('#view .cell').length") == 2)
        names = dt.js("S.scenes")
        check("Hintergründe: zwei verschiedene Spielszenen mit Spieler", len(names) == 2 and names[0] != names[1]
              and all(n in picker.targets for n in names), ", ".join(names))
        spot = picker.targets.get(names[0]) if names else None
        if spot:
            from PIL import Image as _I0
            import io as _io
            got = _I0.open(_io.BytesIO(picker.screenshot(names[0])))
            check("Hintergrund zeigt die Stelle mit dem Spieler", got.size == (cp.PREVIEW_W, cp.PREVIEW_H)
                  and picker.screenshot(names[0]) != picker.screenshot(names[0].split("#")[0]))
        w0 = picker.rows[dt.js("sel[0]")]["path"]
        from PIL import Image as _I
        import numpy as _np
        gen = picker.settings["generated"].get(w0)  # measured without its glow, as the picker does it
        plain = cp.on_screen(cp.open_rgba(cp.IMG_DIR / (gen["base"] if gen else w0)), picker.side)
        look = {k: gen.get(k, v) for k, v in cp.PLAIN.items()} if gen else cp.PLAIN
        a = _np.asarray(cp.render_style(plain, {**look, "glow": 0, "neon": 0}).getchannel("A"))
        xs = _np.nonzero((a >= 128).any(axis=0))[0]
        truth = int(xs.max() - xs.min() + 1) if len(xs) else 0
        shown = dt.js("$('#caption').title")
        check("Pixel-Angabe stimmt mit der Datei", f"{truth} px on your screen" in shown, f"{truth} px laut Datei | {shown}")
        click(".t:not(.on)", 3)  # a crosshair the weapon doesn't have yet
        end = time.time() + 5
        while xml() == before and time.time() < end:
            time.sleep(0.1)
        check("Klick speichert", xml() != before and dt.js("$('#msg').classList.contains('saved')"), dt.js("$('#msg').textContent"))
        click('.dot[data-name="pink"]')
        check("Farbe speichert", caption_has("Pink"))
        # one palette, Glow as a strength: the glow shines in the colour, the crosshair a light tint of it
        click('.dot[data-name="dark blue"]')
        click('#power button[data-level="strong"]')
        check("Glow nimmt die Farbe mit (heller Kern, tiefer Schein)", caption_has("Dark blue") and caption_has("Strong glow")
              and dt.js("JSON.stringify(style.colour)") == "[128,158,255]", dt.js("$('#caption').title") + " " + dt.js("JSON.stringify(style.colour)"))
        click('#power button[data-level="max"]')
        check("Glow-Stärke Max speichert", caption_has("Max glow"), dt.js("$('#caption').title"))
        click('.dot[data-name="pink"]')
        check("andere Farbe bei Glow: Glow wechselt mit", caption_has("Pink · ") and caption_has("glow") and dt.js("JSON.stringify(style.glow_colour)") == "[255,40,170]",
              dt.js("$('#caption').title"))
        click('#power button[data-level="off"]')
        check("Glow aus: die Farbe bleibt, ohne Schein", caption_has("glow", present=False) and caption_has("Pink"), dt.js("$('#caption').title"))
        check("Glow-Zeile immer da (nichts springt)", dt.js("document.querySelector('#power').offsetHeight") > 0)
        # the preview keeps its layout while you check a tile; "now" is a small box in the corner
        cells = dt.js("document.querySelectorAll('#view .cell').length")
        x2, y2 = dt.js("(() => {const t = document.querySelectorAll('.t:not(.on)')[2]; t.scrollIntoView({block: 'center'}); const b = t.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2];})()")
        dt.call("Input.dispatchMouseEvent", type="mouseMoved", x=x2, y=y2)
        end = time.time() + 5
        while not dt.js("!!document.querySelector('.nowchip')") and time.time() < end:
            time.sleep(0.1)
        check("Vorschau bleibt beim Drüberfahren stehen, 'now' als kleines Feld",
              dt.js("document.querySelectorAll('#view .cell').length") == cells and dt.js("!!document.querySelector('.nowchip')"))
        dt.call("Input.dispatchMouseEvent", type="mouseMoved", x=5, y=5)
        # keyboard after a click: the arrow moves on, Enter uses the tile it moved to (not the clicked one)
        x3, y3, right = dt.js("(() => {const ts = [...document.querySelectorAll('#grid .t')]; const t = ts[3]; t.scrollIntoView({block: 'center'}); const b = t.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2, ts[4].dataset.n];})()")
        for kind in ("mousePressed", "mouseReleased"):
            dt.call("Input.dispatchMouseEvent", type=kind, x=x3, y=y3, button="left", clickCount=1)
        dt.call("Input.dispatchMouseEvent", type="mouseMoved", x=5, y=5)
        time.sleep(0.5)
        dt.call("Input.dispatchKeyEvent", type="rawKeyDown", key="ArrowRight", code="ArrowRight", windowsVirtualKeyCode=39)
        dt.call("Input.dispatchKeyEvent", type="keyUp", key="ArrowRight", code="ArrowRight", windowsVirtualKeyCode=39)
        dt.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r")
        dt.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        end = time.time() + 5
        while dt.js("(document.querySelector('#grid .t.on') || {dataset: {}}).dataset.n") != right and time.time() < end:
            time.sleep(0.1)
        check("Tastatur nach Klick: Pfeil weiter, Enter nimmt die neue Kachel",
              dt.js("(document.querySelector('#grid .t.on') || {dataset: {}}).dataset.n") == right
              and dt.js("[...document.querySelectorAll('#grid .t')].filter(t => t.tabIndex === 0).length") == 1,
              dt.js("(document.querySelector('#grid .t.on') || {dataset: {}}).dataset.n") + " statt " + right)
        before_random = xml()
        click('#random')
        end = time.time() + 5
        while xml() == before_random and time.time() < end:
            time.sleep(0.1)
        check("Random wählt ein Crosshair mit Farbe und speichert", xml() != before_random, dt.js("$('#msg').textContent"))
        # Random may pick one that can't grow to 120 %: go on with one that can
        dt.js("post('/api/apply', {rows: sel, base: 'test_gap_cross.png', style: PLAIN})")
        check("danach ein festes Crosshair", caption_has("test_gap_cross.png"))
        dt.js("(() => { const g = $('#scale'); g.value = 120; g.dispatchEvent(new Event('input')); g.dispatchEvent(new Event('change')); })()")
        check("Größen-Regler speichert", caption_has("120%"), dt.js("$('#caption').title") + " | " + dt.js("$('#msg').textContent"))
        click("#undo")
        check("Rückgängig", caption_has("120%", present=False))
        check("keine Fehler im Seiten-Skript", not dt.errors, "; ".join(dt.errors))

        def status(path, method="GET", headers=None, body=None):
            try:
                with urllib.request.urlopen(urllib.request.Request(base + path, method=method, headers=headers or {}, data=body)) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        codes = (status("/api/undo", "POST", {"Content-Type": "text/plain"}, b"{}"),
                 status("/api/undo", "POST", {"Content-Type": "application/json", "Origin": "https://evil.example"}, b"{}"),
                 status("/", headers={"Host": "evil.example"}), status("/img?f=..%5C..%5Cxml%5Ccrosshairs.xml"))
        check("fremde Webseiten können nichts ändern oder lesen", codes == (403, 403, 403, 404), str(codes))
        test_themes(dt, click, cp)
        test_remove_button(dt, click, cp, picker)
        test_page_fixes(dt, cp, picker)
        test_layout(dt, base)
    finally:
        edge.kill()
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(edge.pid)], capture_output=True)
        server.shutdown()


def test_page_fixes(dt, cp, picker):
    print("5d. Meldungen und Strg+Z")
    # your list with the keyboard: Alt+Down moves the focused weapon one place down and it keeps the focus
    order = picker.main_weapons()
    dt.js("document.querySelector('#mainList .w').focus()")
    first_id = dt.js("document.querySelector('#mainList .w').dataset.id")
    dt.call("Input.dispatchKeyEvent", type="rawKeyDown", key="ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40, modifiers=1)
    dt.call("Input.dispatchKeyEvent", type="keyUp", key="ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40, modifiers=1)
    end = time.time() + 5
    while picker.main_weapons()[:2] != [order[1], order[0]] and time.time() < end:
        time.sleep(0.1)
    time.sleep(0.5)
    check("Alt+↓ schiebt die Waffe eins runter, Fokus bleibt", picker.main_weapons()[:2] == [order[1], order[0]]
          and dt.js("document.activeElement.dataset.id") == first_id, str(picker.main_weapons()[:3]))
    check("Pfeil zum Verschieben nimmt keinen Platz weg", dt.js("getComputedStyle(document.querySelector('#mainList .w .move')).position") == "absolute")
    picker.set_weapons(main=order)
    before_msg = (picker.message, picker.saved)
    errors = len(dt.errors)
    used = {r["path"] for r in picker.rows.values()} | {picker.settings["generated"][r["path"]]["base"]
                                                      for r in picker.rows.values() if r["path"] in picker.settings["generated"]}
    in_use = next(iter(used & set(picker.info)), None)
    check("Waffe gewählt: ihr Crosshair ist im offenen Tab zu sehen (Rahmen)", dt.js("document.querySelectorAll('.t.on').length") >= 1,
          dt.js("tab"))
    check("kein Entfernen-✕ auf Crosshairs, die eine Waffe nutzt",
          dt.js("[...document.querySelectorAll('.t.on')].every(t => getComputedStyle(t.querySelector('.del')).display === 'none')"))
    if in_use:
        dt.js(f"post('/api/remove', {{name: {json.dumps(in_use)}}})")
        msg = dt.js("$('#msg').textContent")
        check("Fehlermeldung des Pickers bleibt sichtbar (z.B. 'in use')", "in use" in msg, msg)
    dt.js("(() => { const g = $('#scale'); g.value = 130; g.dispatchEvent(new Event('input')); g.dispatchEvent(new Event('change')); })()")
    def caption_has(text, present=True, timeout=5):  # the page redraws tiles first: wait for it
        end = time.time() + timeout
        while (text in dt.js("$('#caption').title")) != present and time.time() < end:
            time.sleep(0.1)
        return (text in dt.js("$('#caption').title")) == present
    changed = caption_has("130%")
    dt.js("(() => { const g = $('#scale'); g.focus(); g.dispatchEvent(new KeyboardEvent('keydown', {key: 'z', ctrlKey: true, bubbles: true})); })()")
    check("Strg+Z wirkt auch, wenn ein Regler den Fokus hat", changed and caption_has("130%", present=False))
    msg = dt.js("""(async () => {
        const real = window.fetch;
        window.fetch = (u, o) => String(u).includes('/api/state')
            ? Promise.resolve(new Response(JSON.stringify({error: 'Test: XML gesperrt'}), {status: 500})) : real(u, o);
        try { await load(); } finally { window.fetch = real; }
        return $('#msg').textContent; })()""")
    check("Fehler beim Laden wird gezeigt statt still zu hängen", msg == "Test: XML gesperrt" and len(dt.errors) == errors,
          f"{msg}; {dt.errors[errors:]}")
    msg = dt.js("""(async () => {
        const real = renderGrid;
        renderGrid = () => { throw new Error('Test: Anzeige'); };
        try { await load(); } finally { renderGrid = real; }
        return $('#msg').textContent; })()""")
    time.sleep(0.3)
    check("Fehler in der Anzeige heißt nicht 'Picker läuft nicht mehr'", "Test: Anzeige" in msg and "not running" not in msg, msg)
    del dt.errors[errors:]  # that one was on purpose
    msg = dt.js("""(async () => {
        const real = window.fetch;
        window.fetch = () => Promise.reject(new TypeError('weg'));
        try { await send('/api/select', {rows: sel}); } finally { window.fetch = real; }
        pending = 0;  // sent past the queue
        return $('#msg').textContent; })()""")
    check("geschlossener Picker wird als solcher gemeldet", "not running" in msg, msg)
    with picker.lock:  # leave the page as it was, so the layout check measures the same message
        picker.message, picker.saved = before_msg
        picker.rev += 1
    time.sleep(2)


# ---------------------------------------------------------------- 5b. themes

def contrast(a, b):
    """WCAG contrast ratio of two '#rrggbb' colours."""
    def lum(c):
        c = c.strip().lstrip("#")
        rgb = [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        rgb = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_remove_button(dt, click, cp, picker):
    print("5c. Entfernen-Knopf")
    before_msg = (picker.message, picker.saved)
    used = {r["path"] for r in picker.rows.values()} | {picker.settings["generated"][r["path"]]["base"]
                                                      for r in picker.rows.values() if r["path"] in picker.settings["generated"]}
    gen = picker.settings["generated"]
    in_loadouts = {gen[p]["base"] if p in gen else p for rows in picker.settings.get("loadouts", {}).values() for p in rows.values()}
    idx = dt.js("[...document.querySelectorAll('.t')].findIndex(t => !" + json.dumps(sorted(used | in_loadouts)) + ".includes(t.dataset.n))")
    name = dt.js(f"document.querySelectorAll('.t')[{idx}].dataset.n")
    dt.js(f"document.querySelectorAll('.t')[{idx}].dispatchEvent(new MouseEvent('contextmenu', {{bubbles: true, cancelable: true}}))")  # right-click
    armed = dt.js(f"document.querySelectorAll('.t')[{idx}].classList.contains('arm')")
    check("Rechtsklick fragt nur nach, entfernt nichts", armed and (cp.IMG_DIR / name).is_file(), name)
    click(f".t:nth-child({idx + 1}) .del")
    time.sleep(0.6)
    gone = not (cp.IMG_DIR / name).exists() and (cp.IMG_DIR / cp.REMOVED / name).is_file()
    check("Klick auf Remove? verschiebt nach _removed, Kachel weg", gone and not dt.js(f"[...document.querySelectorAll('.t')].some(t => t.dataset.n === {json.dumps(name)})"),
          dt.js("$('#msg').textContent"))
    click("#undo")
    time.sleep(0.6)
    check("Undo holt es zurück", (cp.IMG_DIR / name).is_file() and dt.js(f"[...document.querySelectorAll('.t')].some(t => t.dataset.n === {json.dumps(name)})"))
    in_use = next(iter(used & set(picker.info)), None)
    if in_use:
        try:
            picker.remove(name=in_use)
            blocked = False
        except cp.UserError:
            blocked = True
        check("Crosshair einer Waffe lässt sich nicht entfernen", blocked and (cp.IMG_DIR / in_use).is_file(), in_use)
    with picker.lock:  # leave the page as it was, so the layout check measures the same message
        picker.message, picker.saved = before_msg
        picker.rev += 1
    time.sleep(2)


def test_themes(dt, click, cp):
    print("5b. Zahnrad und Themes")
    click("#gear")
    check("Zahnrad öffnet die Einstellungen", dt.js("$('#settings').open") is True)
    check("Einstellungen nennen die Version", dt.js("$('#version').textContent") == cp.VERSION, dt.js("$('#version').textContent"))
    check("kein Fokusrahmen auf einem Theme beim Öffnen", dt.js("!document.activeElement.classList.contains('theme')"), dt.js("document.activeElement.id || document.activeElement.className"))
    keys = dt.js("THEMES.map(t => t[0])")
    check("alle Themes zur Auswahl", len(keys) >= 2 and dt.js("document.querySelectorAll('.theme').length") == len(keys), str(keys))
    for key in keys:
        v = dt.js(f"(() => {{ applyTheme('{key}'); const s = getComputedStyle(document.documentElement);"
                  " return Object.fromEntries(['--text','--muted','--panel','--chip','--accent','--sel','--sel-text','--bg','--tile'].map(k => [k, s.getPropertyValue(k).trim()])); })()")
        pairs = {"Text auf Fläche": (v["--text"], v["--panel"], 4.5), "grauer Text": (v["--muted"], v["--panel"], 4.5),
                 "Text auf Knopf": (v["--text"], v["--chip"], 4.5), "Auswahl": (v["--sel-text"], v["--sel"], 4.5),
                 "Akzent": (v["--accent"], v["--panel"], 3.0)}
        weak = {name: round(contrast(a, b), 1) for name, (a, b, need) in pairs.items() if contrast(a, b) < need}
        check(f"Theme {key}: lesbarer Kontrast (Text ≥ 4,5:1, Akzent ≥ 3:1)", not weak, str(weak) if weak else
              f"Text {contrast(v['--text'], v['--panel']):.1f}:1, grau {contrast(v['--muted'], v['--panel']):.1f}:1, Akzent {contrast(v['--accent'], v['--panel']):.1f}:1")
        check(f"Theme {key}: Crosshair-Kacheln bleiben dunkel", v["--tile"].lower() == "#202228", v["--tile"])
    click(f".theme[data-theme={keys[-1]}]")
    time.sleep(0.4)
    saved = json.loads(cp.SETTINGS.read_text(encoding="utf-8")).get("theme")
    check("Theme-Wahl wird gespeichert", saved == keys[-1] and dt.js("document.documentElement.dataset.theme") == keys[-1], f"{saved}")
    click(".theme[data-theme=night]")
    dt.js("$('#settings').close()")


# ---------------------------------------------------------------- 6. layout at three window sizes

LAYOUT_SIZES = {"1320x900": (1304, 860), "klein 1024x700": (1008, 660), "maximiert 2560x1440": (2560, 1369)}
TEST_DIR = Path(os.environ.get("LOCALAPPDATA") or HERE) / "XeroCrosshairPicker" / "test"
REFERENCE = TEST_DIR / "layout_reference.json"
LAYOUT_JS = r"""
(() => {
  const box = s => { const b = document.querySelector(s).getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
  const tiles = [...document.querySelectorAll('.t')].map(t => t.getBoundingClientRect());
  const row = tiles.filter(t => Math.abs(t.top - tiles[0].top) < 1);
  const gaps = [...new Set(row.slice(1).map((t, i) => Math.round(t.left - row[i].right)))];
  const tabTops = new Set([...document.querySelectorAll('.tab')].map(t => Math.round(t.getBoundingClientRect().top)));
  const scrolling = ['#weapons', '#look'].filter(s => { const e = document.querySelector(s); return e.scrollHeight > e.clientHeight + 1; });
  const cut = [...document.querySelectorAll('.w .nm, .tab, .seg button, #caption .nm, #msg, .label')]
      .filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent.trim().slice(0, 30));
  // the title may cut the crosshair's name (tooltip), never the weapon's
  if (document.querySelector('#title').firstChild && document.querySelector('#title').firstChild.textContent && document.querySelector('#title').scrollWidth > document.querySelector('#title').clientWidth + 1 && !document.querySelector('#title .sub')) cut.push('#title');
  const offs = [...document.querySelectorAll('#view .cell')].map(cell => { const v = cell.getBoundingClientRect(), i = cell.querySelector('img');
      if (!i) return null; const c = i.getBoundingClientRect();
      return Math.max(Math.abs(c.left + c.width / 2 - (v.left + v.width / 2)), Math.abs(c.top + c.height / 2 - (v.top + v.height / 2))); });
  const s = document.querySelector('#power').getBoundingClientRect();  // the controls you use most: no click needed
  const grab = Math.min(...['#power button', '#fine > summary'].map(k => document.querySelector(k).getBoundingClientRect().height));
  return {
    gaps, tabs_left: Math.round(document.querySelector('#tabs').getBoundingClientRect().left), tile_left: Math.round(row[0].left),
    search_right: Math.round(document.querySelector('#search').getBoundingClientRect().right), tile_right: Math.round(row[row.length - 1].right),
    tab_rows: tabTops.size, tabs_hidden: document.querySelector('#tabs').scrollWidth - document.querySelector('#tabs').clientWidth, scrolling, cut, sliders_visible: s.height > 0 && s.bottom <= innerHeight, grab,
    off_centre: offs.length && offs.every(o => o !== null) ? Math.max(...offs) : null, cells: offs.length,
    geometry: Object.fromEntries(['#weapons', '#pick', '#look', '#bar', '#view', '#dots', '#power', '#fx', '#state'].map(k => [k, box(k)])),
  };
})()
"""


def test_layout(dt, base):
    print("6. Oberfläche: Aufbau und Ausrichtung in drei Fenstergrößen")
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    geometry = {}
    for name, (w, h) in LAYOUT_SIZES.items():
        dt.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
        dt.call("Page.navigate", url=base)
        for _ in range(60):
            if dt.js("typeof S !== 'undefined' && !!S && document.querySelectorAll('.t').length > 0 && document.querySelectorAll('#view .cell img').length > 0 && [...document.querySelectorAll('#view .cell img')].every(i => i.complete)"):
                break
            time.sleep(0.1)
        time.sleep(0.8)
        m = dt.js(LAYOUT_JS)
        geometry[name] = m["geometry"]
        png = dt.call("Page.captureScreenshot", format="png")["data"]
        (TEST_DIR / f"layout_{name.split()[0]}.png").write_bytes(base64.b64decode(png))
        check(f"{name}: Kacheln überall 8 px Abstand", m["gaps"] == [8], f"{m['gaps']} px")
        check(f"{name}: Tabs und erste Kachel links bündig", m["tabs_left"] == m["tile_left"], f"{m['tabs_left']} / {m['tile_left']}")
        check(f"{name}: Suche in der Kopfzeile, nicht über die Kacheln hinaus", m["search_right"] <= m["tile_right"] + 1, f"{m['search_right']} / {m['tile_right']}")
        check(f"{name}: Tab-Leiste in einer Zeile", m["tab_rows"] == 1, f"{m['tab_rows']} Zeilen")
        check(f"{name}: alle Reiter ganz zu sehen", m["tabs_hidden"] <= 0, f"{m['tabs_hidden']} px abgeschnitten")
        check(f"{name}: keine Spalte scrollt (außer dem Raster)", not m["scrolling"], ", ".join(m["scrolling"]))
        check(f"{name}: kein Text abgeschnitten", not m["cut"], ", ".join(m["cut"]))
        check(f"{name}: Farbe und Glow ohne Klick sichtbar", m["sliders_visible"])
        check(f"{name}: Regler mindestens 20 px hoch greifbar", m["grab"] >= 20, f"{m['grab']} px")
        check(f"{name}: Crosshair in jedem Vorschau-Feld genau mittig", m["off_centre"] is not None and m["off_centre"] <= 1,
              f"{m['cells']} Felder, höchstens {m['off_centre']} px daneben")
    # The right column has rows that show only when they apply (Strength with a glow, Line where steps exist):
    # one reference per such state, so the check doesn't depend on how your weapon happens to look.
    fine = dt.js("document.querySelector('#fine').open")
    reference = REFERENCE.with_name(REFERENCE.stem + ("_fine" if fine else "") + ".json")
    if reference.exists():
        ref = json.loads(reference.read_text(encoding="utf-8"))
        moved = [f"{size} {key} {b} statt {ref[size][key]}" for size, boxes in geometry.items() for key, b in boxes.items()
                 if size in ref and key in ref[size]
                 and max(abs(x - y) for x, y in list(zip(b, ref[size][key]))[:3 if key == "#state" else 4]) > 2]  # the status grows with its text
        check("Aufbau gleich wie in der abgenommenen Referenz (±2 px)", not moved, ", ".join(moved[:4]))
    else:
        reference.write_text(json.dumps(geometry, indent=1), encoding="utf-8")
        print(f"  --     Referenz angelegt: {reference}  (Bilder daneben: layout_*.png)")


def test_start(cp, picker, tmp):
    print("1b. Start")
    t = time.perf_counter()
    again = cp.Picker()
    took = time.perf_counter() - t
    same = [(x["name"], x["shape"], x["kind"]) for x in again.tiles] == [(x["name"], x["shape"], x["kind"]) for x in picker.tiles]
    check("zweiter Start liest die Bilder aus dem Zwischenspeicher (gleiche Kacheln)", same and took < 0.3, f"{took:.2f}s")
    # every crosshair finds its tab by its shape, on any canvas, with a dark rim or without
    from PIL import Image, ImageDraw
    forms = {
        "Dots": lambda d: d.ellipse((56, 56, 63, 63), fill="white"),
        "Lines": lambda d: d.rectangle((59, 54, 60, 65), fill="white"),
        "Crosses": lambda d: [d.rectangle(b, fill="white") for b in ((59, 48, 60, 55), (59, 64, 60, 71), (48, 59, 55, 60), (64, 59, 71, 60))],
        "T / X": lambda d: [d.rectangle(b, fill="white") for b in ((59, 64, 60, 71), (48, 59, 55, 60), (64, 59, 71, 60))],
        "Circles": lambda d: d.ellipse((44, 44, 75, 75), outline="white", width=2),
        "Patterns": lambda d: [d.ellipse((x, y, x + 5, y + 5), fill="white") for x, y in ((57, 45), (45, 65), (69, 65))],
        "Shapes": lambda d: d.line((50, 68, 59.5, 58, 69, 68), fill="white", width=3),
    }
    wrong = []
    for kind, draw in forms.items():
        for zoom in (1, 2):
            for rim in (0, 1):
                im = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
                draw(ImageDraw.Draw(im))
                im = cp.make_variant(im.resize((120 * zoom, 120 * zoom), Image.NEAREST), None, outline=rim)
                if (got := cp.analyse(im)["kind"]) != kind:
                    wrong.append(f"{kind} x{zoom} Rand {rim}: {got}")
    check("jede Form landet in ihrem Reiter", not wrong and list(forms) == [k for k in cp.TABS if k not in ("OS", "Animated")], "; ".join(wrong))
    check("os_-Dateien haben ihren eigenen Reiter", [t["name"] for t in picker.tiles if t["kind"] == "OS" and t["name"] == "os_test.png"] == ["os_test.png"]
          and all((t["kind"] == "OS") == (t["name"].lower().startswith("os_") and t["kind"] != "Animated") for t in picker.tiles))
    check("animierte GIFs haben ihren eigenen Reiter", [t["kind"] for t in picker.tiles if t["name"] == "anim_moving_by_tester.gif"] == ["Animated"])
    from PIL import Image as _Im
    import io as _io
    name, pink = "anim_moving_by_tester.gif", {**cp.PLAIN, "colour": [255, 148, 213], "glow": 4}
    with _Im.open(_io.BytesIO(picker.picture({"f": name, "box": "128", "z": "3", "s": json.dumps(pink)}))) as im:
        check("animierte GIFs bewegen sich im Picker", getattr(im, "n_frames", 1) == 3 and im.size == (128, 128), f"{getattr(im, 'n_frames', 1)} Bilder")
    check("animierte GIFs bleiben beim Einfärben die Original-Datei", picker.realise(name, pink) == name)
    check("Name nennt den Urheber", cp.crosshair_name(name) == "Moving by tester", cp.crosshair_name(name))
    sizes = {k: sum(t["kind"] == k and t.get("lead", True) and not t["extra"] for t in picker.tiles) for k in cp.TABS}
    check("kein Reiter ist überladen", sum(sizes.values()) < 60 or max(sizes.values()) <= sum(sizes.values()) * 0.4, str(sizes))
    name = picker.tiles[0]["name"]
    os.utime(cp.IMG_DIR / name, None)
    again.refresh()
    check("geändertes Bild wird neu gelesen", again.analysed[name]["v"] == (cp.IMG_DIR / name).stat().st_mtime_ns)

    page = tmp / "page.html"
    shutil.copy(cp.PAGE, page)
    real_page, cp.PAGE = cp.PAGE, page
    before = cp.code_version()
    page.write_text(page.read_text(encoding="utf-8") + "<!-- new -->", encoding="utf-8")
    check("neuer Stand der Seite = neue Version", cp.code_version() != before)
    cp.PAGE = real_page

    server = cp.PickerServer(("127.0.0.1", 0), cp.Handler)
    server.picker, server.version = picker, "old"
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def app_loop():  # what the running app does when asked to quit
        while not server.quit_requested:
            time.sleep(0.05)
        server.shutdown()
        server.server_close()

    threading.Thread(target=app_loop, daemon=True).start()
    check("laufender Picker meldet seine Version", cp.running_version(port) == "old")
    check("alter Picker macht Platz für den neuen", cp.ask_to_quit(port) and server.quit_requested)


def test_share(cp, picker, tmp):
    import base64, io
    from PIL import Image
    print("4c. Eigenes Vorschaubild und Spielordner (zum Weitergeben)")
    buf = io.BytesIO()
    Image.new("RGB", (1600, 900), (30, 120, 200)).save(buf, "PNG")
    picker.set_background(data="data:image/png;base64," + base64.b64encode(buf.getvalue()).decode())
    scenes = picker.state()["scenes"]
    shot = picker.screenshot(scenes[0]) if scenes else None
    check("eigenes Bild wird die Vorschau (ein Feld)", len(scenes) == 1 and scenes[0].startswith("@") and shot is not None, f"{scenes}")
    if shot:
        px = Image.open(io.BytesIO(shot)).convert("RGB").getpixel((360, 360))
        check("Vorschau zeigt das eigene Bild", all(abs(a - b) < 12 for a, b in zip(px, (30, 120, 200))), f"{px}")
    check("eigenes Bild liegt nicht im Spielordner", not list(tmp.rglob("own_*.jpg")) or all("data" in str(f) for f in tmp.rglob("own_*.jpg")))
    try:
        picker.set_background(data="data:image/png;base64," + base64.b64encode(b"kein Bild").decode())
        bad = False
    except cp.UserError:
        bad = True
    check("kaputte Datei: verständliche Meldung, altes Bild bleibt", bad and picker.state()["scenes"] == scenes)
    picker.set_background(data=None)
    check("zurück zu den Spiel-Screenshots", not picker.state().get("ownBackground") and len(picker.state()["scenes"]) == 2,
          f"{picker.state()['scenes']}")
    check("Spielordner erkannt (xml + crosshairs)", cp.is_game_folder(tmp) and not cp.is_game_folder(tmp / "crosshairs"))
    old_env = os.environ.get("CROSSHAIR_PICKER_GAME")
    os.environ["CROSSHAIR_PICKER_GAME"] = str(tmp)
    try:
        check("Spielordner aus CROSSHAIR_PICKER_GAME", cp.find_game_folder() == tmp)
    finally:
        if old_env is None:
            os.environ.pop("CROSSHAIR_PICKER_GAME")
        else:
            os.environ["CROSSHAIR_PICKER_GAME"] = old_env


def test_review(cp, picker, tmp):
    from PIL import Image
    print("4d. Sicherung, Dateinamen, Auflösung, Ordner (Experten-Review)")
    orig = cp.XML.with_name("crosshairs.xml.orig")
    check("Original-XML einmal gesichert (.orig)", orig.is_file())
    first = orig.read_bytes() if orig.is_file() else b""
    picker.backed_up = False  # as at the next start
    revo = "2010002|"
    picker.apply([revo], base="circle1.dds", style={**cp.PLAIN, "colour": [255, 0, 0], "name": "red"})
    check(".orig wird bei späteren Sitzungen nie überschrieben", orig.read_bytes() == first)
    check("Neustart-Hinweis nennt am Anfang den ganzen Befehl",
          "reload crosshairs" in cp.Picker.reload_hint(type("P", (), {"settings": {"saves": 0}})())
          and "↑" in cp.Picker.reload_hint(type("P", (), {"settings": {"saves": 5}})()))
    text = '<crosshair id="1" path="R&amp;D.png" /><crosshair id="2"><primary path="a&amp;b.png" /></crosshair>'
    check("&amp; in der XML wird als & gelesen", [p for _, _, p in cp.parse_slots(text)] == ["R&D.png", "a&b.png"])
    # another resolution: files in use are drawn again for the new square
    name = picker.rows[revo]["path"]
    Image.new("RGBA", (90, 90)).save(cp.IMG_DIR / name)
    picker.redraw_for_resolution()
    with Image.open(cp.IMG_DIR / name) as im:
        check("andere Auflösung: benutzte Varianten neu gezeichnet", im.size == (picker.side, picker.side), f"{im.size}")
    check("Ordner beschreibbar erkannt", cp.writable(cp.IMG_DIR))
    shots = picker.shots
    picker.shots = []
    st = picker.scene_names()
    picker.shots = shots
    check("ohne Screenshots: ein neutrales Feld mit Hinweis", st == {"scenes": [""], "noShots": True}, f"{st}")
    check("Hotkeys sind aus, solange nicht eingeschaltet", not picker.settings.get("hotkeys"))

    # your own weapon list: order and which are on top
    order = picker.main_weapons()
    other = next(i.split("|")[0] for i, r in picker.rows.items() if not r["main"])
    picker.set_weapons(main=[other, order[1], order[0]])
    tops = [r["weapon"] for r in picker.rows.values() if r["main"]]
    check("eigene Waffenliste: Reihenfolge und welche oben stehen", tops[0] == cp.NAMES.get(other, other)
          and not picker.rows[next(i for i in picker.rows if i.startswith(order[2] + "|"))]["main"], ", ".join(tops))
    picker.set_weapons(main=order)
    check("eigene Waffenliste zurückgesetzt", picker.main_weapons() == order)

    # another screen resolution set by hand: everything is drawn for it, and Auto goes back
    side = picker.side
    picker.set_game_height(height=1080)
    used = picker.rows[revo]["path"]
    with Image.open(cp.IMG_DIR / used) as im:
        drawn = im.size
    check("Auflösung von Hand: Quadrat und benutzte Varianten passen dazu (1080p = 90 px)", picker.side == 90 and drawn == (90, 90), f"{drawn}")
    picker.set_game_height(height=None)
    check("Auflösung zurück auf Auto", picker.side == side and "game_height" not in picker.settings, f"{picker.side}")

    # colour and glow for all weapons: every weapon keeps its own crosshair and size
    mains = [i for i, r in picker.rows.items() if r["main"]][:3]
    picker.apply([mains[0]], base="circle1.dds", style={**cp.PLAIN, "colour": [255, 255, 255], "name": "white", "scale": 130})
    before = {i: (picker.base_of(i), picker.style_of(i)["scale"]) for i in mains}
    picker.apply(mains, style={**cp.PLAIN, "colour": [0, 230, 255], "name": "cyan", "glow": 4, "glow_colour": [20, 40, 220]},
                 fields=["colour", "name", "glow", "glow_colour", "strength"])
    after = {i: (picker.base_of(i), picker.style_of(i)) for i in mains}
    check("Farbe für alle: jede Waffe behält Crosshair und Größe, bekommt Farbe + Glow",
          all(after[i][0] == before[i][0] and after[i][1]["scale"] == before[i][1] and after[i][1]["name"] == "cyan"
              and after[i][1]["glow_colour"] == [20, 40, 220] for i in mains), str({i: after[i][1]["name"] for i in mains}))

    # several weapons picked: a control changes only its own value, each keeps the rest
    picker.apply([mains[1]], style={**picker.style_of(mains[1]), "line": 0, "scale": 90})
    picker.apply(mains[:2], style={**picker.style_of(mains[0]), "outline": 2}, fields=["outline"])
    check("mehrere Waffen: nur der geänderte Wert für alle, Größe bleibt je Waffe",
          picker.style_of(mains[1])["scale"] == 90 and picker.style_of(mains[0])["outline"] == 2 == picker.style_of(mains[1])["outline"],
          f"{picker.style_of(mains[1])['scale']} / {picker.style_of(mains[1])['outline']}")

    # loadouts: save, change, put back in one step (and one undo)
    saved = {i: r["path"] for i, r in picker.rows.items()}
    picker.loadout(action="save", name="Test")
    picker.apply([mains[0]], base="1dot.png", style=dict(cp.PLAIN))
    steps = len(picker.undo_stack)
    picker.loadout(action="load", name="Test")
    check("Loadout speichern und zurückholen", {i: r["path"] for i, r in picker.rows.items()} == saved
          and len(picker.undo_stack) == steps + 1 and any(l["current"] for l in picker.loadout_list()))
    picker.loadout(action="delete", name="Test")
    check("Loadout löschen", "Test" not in picker.settings["loadouts"])

    # a loadout protects its crosshairs, and one whose file is gone anyway still brings back the rest
    picker.apply([mains[0]], base="test_t.png", style=dict(cp.PLAIN))
    picker.loadout(action="save", name="Test")
    there = picker.rows[mains[1]]["path"]
    picker.apply(mains[:2], base="test_corners.png", style=dict(cp.PLAIN))
    try:
        picker.remove(name="test_t.png")
        said = ""
    except cp.UserError as err:
        said = str(err)
    check("Crosshair eines Loadouts lässt sich nicht entfernen", "loadout Test" in said and (cp.IMG_DIR / "test_t.png").is_file(), said)
    (cp.IMG_DIR / "test_t.png").rename(tmp / "test_t.png")
    picker.loadout(action="load", name="Test")
    check("Loadout mit fehlendem Crosshair: der Rest kommt zurück, Meldung nennt die Waffe",
          picker.rows[mains[1]]["path"] == there and picker.rows[mains[0]]["path"] == "test_corners.png"
          and picker.rows[mains[0]]["weapon"] in picker.message, picker.message)
    (tmp / "test_t.png").rename(cp.IMG_DIR / "test_t.png")
    picker.settings["saves"] = 0
    picker.apply([mains[0]], base="1dot.png", style=dict(cp.PLAIN))
    picker.loadout(action="load", name="Test")
    check("Neustart-Hinweis zählt jedes Speichern einmal", picker.settings["saves"] == 2, str(picker.settings["saves"]))
    picker.loadout(action="delete", name="Test")

    # Undo after another resolution was set: the crosshair it brings back has the new size
    picker.apply([mains[0]], base="test_gap_cross.png", style={**cp.PLAIN, "colour": [255, 40, 170], "name": "pink"})
    old = picker.rows[mains[0]]["path"]
    picker.apply([mains[0]], base="1dot.png", style=dict(cp.PLAIN))
    picker.set_game_height(height=1080)
    picker.undo()
    with Image.open(cp.IMG_DIR / old) as im:
        check("Rückgängig nach Auflösungswechsel: richtige Größe", picker.rows[mains[0]]["path"] == old and im.size == (90, 90), f"{im.size}")
    picker.set_game_height(height=None)

    # look-alike families: one tile per design, the other fields of view behind it
    fams = [t for t in picker.tiles if t.get("family")]
    leads = [t for t in fams if t["lead"]]
    check("Gleiche Crosshairs für andere FOV sind zusammengefasst", any(t["name"] == "test_w_75fov.png" for t in leads) and all("75fov" in t["name"] or t["lead"] for t in leads),
          f"{len(leads)} Familien, {len(fams) - len(leads)} Kacheln dahinter")

    # a typo in the settings file: put aside, never overwritten, the page says so
    good = cp.SETTINGS.read_text(encoding="utf-8")
    cp.SETTINGS.write_text(good[:-3] + ",}", encoding="utf-8")
    cp.SETTINGS_PROBLEM = None
    data = cp.load_settings()
    broken = cp.SETTINGS.with_name(cp.SETTINGS.name + ".broken")
    check("kaputte Einstellungen: als .broken behalten, Meldung", data == {} and broken.is_file() and cp.SETTINGS_PROBLEM
          and broken.read_text(encoding="utf-8").startswith(good[:20]), str(cp.SETTINGS_PROBLEM)[:60])
    broken.unlink()
    cp.SETTINGS.write_text(good, encoding="utf-8")
    cp.SETTINGS_PROBLEM = None

    # values of the wrong kind: the picker starts with the rest, and a copy of the file is kept
    fine = json.loads(good)
    name = next(iter(fine["generated"]))
    odd = {"loadouts": [], "shot_pair": None, "saves": "x", "background": 5, "window": 1, "favourites": [1, "1dot.png"],
           "shot_scene": {"a.jpg": 3}, "generated": {name: fine["generated"][name], "gen_x.png": 5, "..\\x.png": fine["generated"][name]}}
    cp.SETTINGS.write_text(json.dumps({**fine, **odd}), encoding="utf-8")
    try:
        kept = cp.Picker().settings
        time.sleep(0.5)  # its background thread saves the settings too
        check("falsche Werte in den Einstellungen: Start klappt, Rest und Kopie bleiben", kept["favourites"] == ["1dot.png"]
              and name in kept["generated"] and not {"gen_x.png", "..\\x.png"} & set(kept["generated"]) and broken.is_file() and bool(cp.SETTINGS_PROBLEM), str(cp.SETTINGS_PROBLEM))
    except Exception as err:
        check("falsche Werte in den Einstellungen: Start klappt, Rest und Kopie bleiben", False, repr(err))
    broken.unlink(missing_ok=True)
    cp.SETTINGS.write_text(good, encoding="utf-8")
    cp.SETTINGS_PROBLEM = None

    # a generated file knows its recipe; one the XML needs but that is gone is drawn again
    name = picker.rows[revo]["path"]
    recipe = cp.recipe_of(cp.IMG_DIR / name)
    check("Variante trägt ihr Rezept in der Datei", bool(recipe) and recipe["base"] == picker.settings["generated"][name]["base"], str(recipe)[:80])
    saved = picker.settings["generated"].pop(name)
    (cp.IMG_DIR / name).unlink()
    picker.settings["generated"][name] = saved
    picker.redraw_for_resolution()
    check("fehlende Variante (z.B. nach Wiederherstellen der Sicherung) wird neu gezeichnet", (cp.IMG_DIR / name).is_file())


def test_undo(cp, picker):
    print("4b. Rückgängig")
    iid = next(iter(picker.rows))
    picker.apply(rows=[iid], style={**cp.PLAIN, "scale": 140})
    steps = len(picker.undo_stack)
    real = cp.write_xml

    def broken(text):
        raise OSError("Test: Datei gesperrt")
    cp.write_xml = broken
    try:
        picker.undo()
        failed = False
    except cp.UserError:
        failed = True
    finally:
        cp.write_xml = real
    check("Rückgängig scheitert beim Schreiben: Schritt bleibt erhalten", failed and len(picker.undo_stack) == steps)
    outside = cp.read_xml() + "\n"
    time.sleep(0.05)
    cp.write_xml(outside)  # someone else edits the XML
    picker.refresh()
    try:
        picker.undo()
    except cp.UserError:
        pass
    check("Änderung von außen wird von Rückgängig nicht überschrieben",
          cp.read_xml() == outside and not any(isinstance(s, str) for s in picker.undo_stack))


def main():
    started = time.time()
    tmp = copy_files()
    try:
        cp = load_picker(tmp)
        picker = cp.Picker()
        # A part's name as argument runs only that part: every run has its own copy, so they can run at once
        parts = {"writing_xml": lambda: test_writing(cp, picker, [0]), "writing_settings": lambda: test_writing(cp, picker, [1]), "start": lambda: test_start(cp, picker, tmp),
                 "rendering": lambda: test_rendering(cp, picker), "game": lambda: test_against_game(cp),
                 "page": lambda: test_page(cp, picker, tmp),
                 "review": lambda: (test_undo(cp, picker), test_share(cp, picker, tmp), test_review(cp, picker, tmp), test_cleanup(cp, picker))}
        for name in sys.argv[1:] or parts:
            parts[name]()
    finally:
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)
    failed = results.count(False)
    print(f"\n{len(results) - failed} von {len(results)} Prüfungen OK" + (f", {failed} FEHLER" if failed else "") + f"  ({time.time() - started:.0f}s)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
