"""Xero crosshair picker.

Three steps from left to right: pick a weapon, move over a crosshair to check it
on a game screenshot, click it to use it. The choice is saved straight into
xml/crosshairs.xml (comments and layout are kept). Then press F11 in game.

The interface is crosshair_picker.html, shown in its own window: a native one
(pywebview/WebView2, as in Crosshair Picker.exe, see build_app.py) or, without
pywebview, an Edge/Chrome app window. This file is the backend behind it (a small
web server on 127.0.0.1 only). Python needs Pillow and numpy.

Colours, glow, outline and size are not separate files you have to keep: the
picker renders gen_<shape>_<colour>_<id>.png from the shape image and points
the XML at it. Unused gen_ files are removed on exit.

Global hotkeys, off unless "hotkeys": true is set in crosshair_picker.json (they also work while the game is focused):
  Ctrl+Alt+Right / Left       next / previous crosshair of the open tab
  Ctrl+Alt+PgDn / PgUp        next / previous colour
  Ctrl+Alt+Down / Up          next / previous weapon

Favourites and options are stored in crosshair_picker.json.
"""
import ctypes
import functools
import hashlib
import io
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from collections import OrderedDict
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape, unescape

import numpy as np
from PIL import Image, ImageChops, ImageFilter, ImageStat, ImageTk

VERSION = "1.3.2"  # shown in Settings; a release tag has to be "v" + this (release.yml checks it)
APP_DIR = Path(__file__).resolve().parent  # the picker's own files (page, icon)
# Browser profile and log: not next to the game, that folder is in OneDrive.
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or APP_DIR) / "XeroCrosshairPicker"
GAME_FILE = DATA_DIR / "game_folder.txt"  # the Xero folder picked at the first start (shared app)


def is_game_folder(path):
    return (path / "xml" / "crosshairs.xml").is_file() and (path / "crosshairs").is_dir()


def find_game_folder():
    """The Xero folder: given by CROSSHAIR_PICKER_GAME, the picker's own folder, or the one picked before."""
    if os.environ.get("CROSSHAIR_PICKER_GAME"):
        return Path(os.environ["CROSSHAIR_PICKER_GAME"])
    if is_game_folder(APP_DIR):
        return APP_DIR
    try:
        saved = Path(GAME_FILE.read_text(encoding="utf-8-sig").strip())
        if is_game_folder(saved):
            return saved
    except (OSError, ValueError):
        pass
    return None


def set_game_folder(root):
    global ROOT, XML, BACKUP, ORIGINAL, IMG_DIR, SHOT_DIR, SETTINGS
    ROOT = Path(root)
    XML = ROOT / "xml" / "crosshairs.xml"
    BACKUP = ROOT / "xml" / "crosshairs.xml.bak"  # as it was before this session's first change
    ORIGINAL = ROOT / "xml" / "crosshairs.xml.orig"  # as it was before the picker ever changed it
    IMG_DIR = ROOT / "crosshairs"
    SHOT_DIR = ROOT / "screenshots"
    SETTINGS = ROOT / "crosshair_picker.json"


set_game_folder(find_game_folder() or APP_DIR)
REMOVED = "_removed"  # sub-folder of IMG_DIR: crosshairs you removed (move them back to restore)
# Preview backgrounds: spots in your screenshots where a player stands, as if you were aiming at him
# (picked by hand, 2026-11). Shown in pairs; a click on the preview shows the next pair.
# Name, then the spot as a share of the screen width and height.
TARGETS = [
    ("S4_20250311_212519.jpg", 0.850, 0.500),  # a player close by
    ("S4_20240721_000614.jpg", 0.403, 0.430),  # a player on the wooden stairs
    ("S4_20250820_205130.jpg", 0.676, 0.410),  # a player in black, sky behind
    ("S4_20240824_185134.jpg", 0.846, 0.262),  # a player on the wall, far
    ("S4_20240717_232220.jpg", 0.254, 0.435),  # player climbing the stairs
    ("S4_20250311_212519.jpg", 0.228, 0.180),  # a player jumping, far
]
ICON = APP_DIR / "crosshair_picker.ico"
PAGE = APP_DIR / "crosshair_picker.html"
BG_DIR = DATA_DIR / "backgrounds"  # your own preview picture (picked with the picture button)
PORT = int(os.environ.get("CROSSHAIR_PICKER_PORT", 47619))
EXTS = {".png", ".dds", ".gif", ".tga", ".jpg", ".jpeg", ".bmp"}
SHOT_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
GEN_PREFIX = "gen_"
PREVIEW_W, PREVIEW_H = 720, 720  # background piece for the preview; the box shows as much of it as fits

COLOURS = [("original", None), ("white", (255, 255, 255)), ("red", (255, 30, 40)), ("orange", (255, 110, 0)),
           ("yellow", (255, 225, 0)), ("green", (0, 220, 90)), ("cyan", (0, 190, 255)), ("blue", (40, 120, 255)),
           ("dark blue", (0, 60, 255)), ("purple", (150, 50, 255)), ("pink", (255, 40, 170))]
# Ready-made looks: colour plus effects in one click. "pink glow" matches the
# hand-made *_pink_glow.png crosshairs (light pink core, deep pink soft glow).
LOOKS = [("pink glow", {"colour": [255, 130, 205], "glow": 4, "strength": 60, "glow_colour": [255, 26, 160]})]
# Glow tones, chosen apart from the crosshair's colour (a white cross with a dark blue glow).
# Pink is the glow of the hand-made *_pink_glow crosshairs and of the "pink glow" look.
GLOWS = [("pink", (255, 26, 160)), ("red", (255, 30, 40)), ("orange", (255, 110, 0)), ("gold", (255, 180, 0)),
         ("green", (0, 220, 90)), ("cyan", (0, 190, 255)), ("blue", (40, 120, 255)), ("dark blue", (0, 60, 255)),
         ("purple", (150, 50, 255)), ("white", (255, 255, 255))]
OLD_GLOWS = [("dark blue", (20, 40, 220)), ("blue", (40, 110, 255))]  # earlier tones: files made with them keep their names
GLOW_SIZE, GLOW_STRENGTH = 4, 60  # as the hand-made glow crosshairs
# How strong a glow is: (name, blur size, strength). Soft is the hand-made look; Strong is what a new glow gets.
GLOW_LEVELS = [("soft", 4, 60, 0), ("strong", 5, 160, 1), ("max", 6, 260, 2)]  # last: neon (see NEON)
# Neon glow: the crosshair itself shines in a strong colour, the light reaches only 1-2 px past its lines, so what
# is behind stays visible. Layers of light hugging the shape (radius in screen pixels at 1440p, gain), the dark rim
# given way to the light, the core pulled towards the glow's tone (sat) and a little hotter (towards white).
# Max is the same tight light, more intense and more colour; not wider.
NEON = {1: {"layers": ((0.6, 16), (1.3, 10)), "rim": 0.05, "hot": 0.35, "sat": 0.2},
        2: {"layers": ((0.7, 24), (1.4, 16)), "rim": 0.0, "hot": 0.2, "sat": 0.45}}
PLAIN = {"colour": None, "name": "original", "glow": 0, "strength": 60, "outline": 0, "glow_colour": None, "scale": 100,
         "line": 0, "neon": 0}
LINE_MAX, OUTLINE_MAX = 4, 2  # slider ends; Line stops earlier where a gap would close (line_range)
# How the game draws a crosshair (measured on screenshots, 2026-11): every image is stretched to a
# square of 1/12 of the screen height (90 px at 1080p, 120 px at 1440p), whatever its pixel size.
# Only the crosshair's share of the image decides its size on screen, so a rendered file has to
# keep the canvas of its base image.
SCREEN_SHARE = 12
# The game shrinks with mipmaps (trilinear filtering): measured on screenshots, plain bilinear
# stretching was 3-7x further off at 1080p. Generated files are therefore rendered at the size of
# the game's square, so the game draws them 1:1 and the preview is exactly what the game shows.
RENDER = 3  # part of generated file names; bump when the same settings should give another file
DRAWN = 2  # inside generated files; bump when they should be drawn again under the same name
EFFECT_CANVAS = 180  # glow numbers mean pixels on an image of this size (outline: pixels on screen)
# Colour hotkeys step through these.
COLOUR_CYCLE = [(name, {"colour": list(rgb) if rgb else None, "glow_colour": None}) for name, rgb in COLOURS] + LOOKS
TABS = ["Dots", "Lines", "Crosses", "T / X", "Circles", "Patterns", "Shapes",  # by shape, see kind_of
        "OS",  # by name: art and effect crosshairs, files that start with os_
        "Animated"]  # GIFs that move
THEMES = ["night", "ocean", "mint", "black", "light"]
FAV_TAB = "★"

NAMES = {
    "2000001": "Plasma Sword", "2000002": "Counter Sword", "2000003": "Storm Bat",
    "2000006": "Spy Dagger", "2000010": "Twin Blades", "2000013": "Breaker",
    "2000017": "Sigma Blade", "2000018": "Katana", "2000029": "Exo Scythe",
    "2000030": "Iron Boots", "2000036": "Metallic Fist", "2000063": "Vital Shock",
    "2010001": "Submachine Gun", "2010002": "Revolver", "2010004": "Semi Rifle",
    "2010006": "Smash Rifle", "2010007": "Handgun", "2010008": "Burst Shotgun",
    "2010015": "Homing Rifle", "2010016": "Air Gun", "2010018": "Spark Rifle",
    "2010019": "Shockwave Gun", "2010024": "Assault Rifle", "2010028": "Dual Magnum",
    "2011337": "Light Shotgun", "2020001": "Heavy Machine Gun", "2020002": "Gauss Rifle",
    "2020005": "Turret", "2020007": "Lightmachine Gun", "2030001": "Rail Gun",
    "2030002": "Cannonade", "2030006": "Sharpshooter", "2040001": "Sentry Gun",
    "2040003": "Senti Nell", "2050001": "Mine Gun", "2050004": "Rescue Gun",
    "2051337": "Air Gun (2)", "2060001": "Mind Energy", "2060002": "Mind Shock",
}
SLOT_LABEL = {"": "", "primary": "", "secondary": " (zoomed)"}
# Shown first (in this order) and in bold: Handgun, Semi, Assault, SMG, Smash, Homing, Revolver, Burst.
MAIN_WEAPONS = ["2010007", "2010004", "2010024", "2010001", "2010006", "2010015", "2010002", "2010008"]
# Weapons whose zoomed (secondary) crosshair always follows the normal one; shown as one row.
LINKED_ZOOM = {"2010004"}  # Semi Rifle

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
VK_PRIOR, VK_NEXT, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x21, 0x22, 0x25, 0x26, 0x27, 0x28
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
HOTKEYS = {  # id: (modifiers, key, action)
    1: (MOD_CONTROL | MOD_ALT, VK_RIGHT, "next"),
    2: (MOD_CONTROL | MOD_ALT, VK_LEFT, "prev"),
    3: (MOD_CONTROL | MOD_ALT, VK_DOWN, "next_weapon"),
    4: (MOD_CONTROL | MOD_ALT, VK_UP, "prev_weapon"),
    5: (MOD_CONTROL | MOD_ALT, VK_NEXT, "next_colour"),
    6: (MOD_CONTROL | MOD_ALT, VK_PRIOR, "prev_colour"),
}

COMMENT = re.compile(r"<!--.*?-->", re.S)
ELEM = re.compile(r'<crosshair\s+id="(\d+)"(.*?)(?:/>|>(.*?)</crosshair>)', re.S)
PATH = re.compile(r'path="([^"]*)"')
SUB = re.compile(r'<(primary|secondary)\s+path="([^"]*)"')
FAMILY = re.compile(r"_(\d{2,3})fov")  # neu_w_smg_75fov -> family neu_w_smg
COPY_HINT = re.compile(r"kopie|copy|\(\d+\)|~$", re.I)


HINT = "Move over a crosshair to check it, click to use it."


class UserError(Exception):
    """A problem the page should show as a message."""


NOT_WRITABLE = ("Can't write to the Xero folder (no permission). Move the game out of \"Program Files\", "
                "or check that crosshairs.xml is not read-only.")


def drawn_for(path, base, side):
    """True if a generated file is up to date: drawn for the game's square of this size, after the last
    change to its base image, and by this version of the drawing code."""
    try:
        with Image.open(path) as im:
            drawn = json.loads(im.text.get(STYLE_KEY, "{}")).get("drawn") if hasattr(im, "text") else None
            return im.size == (side, side) and drawn == DRAWN and path.stat().st_mtime_ns >= base.stat().st_mtime_ns
    except (OSError, ValueError, AttributeError):
        return False


def writable(folder):
    """True if new files can be made in folder (and removed again)."""
    probe = folder / ".picker_write_test"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def read_xml():
    with open(XML, encoding="utf-8", newline="") as f:
        return f.read()


WRITING = threading.Lock()  # two writers at once would take each other's .tmp file away


def write_atomic(path, text):
    """Readers (the game at F11, OneDrive) see the old or the new file, never a half-written one."""
    with WRITING:
        part = path.with_name(path.name + ".tmp")
        with open(part, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for _ in range(40):
            try:
                os.replace(part, path)
                return
            except PermissionError:  # someone has the file open for a moment
                time.sleep(0.05)
        os.replace(part, path)


def write_xml(text):
    write_atomic(XML, text)


BOOT = int(time.time() * 1000)  # tells the page a newer picker answered (its rev counts start again)
SETTINGS_PROBLEM = None  # set when crosshair_picker.json could not be read: the page says so


def put_aside(copy):
    """Keeps a damaged crosshair_picker.json as crosshair_picker.json.broken (.broken2, ... if there is one
    already) and returns that name. copy: the file itself stays too, because most of it is still used."""
    n = 1
    while (broken := SETTINGS.with_name(f"{SETTINGS.name}.broken{n if n > 1 else ''}")).exists():
        n += 1
    try:
        if copy:
            shutil.copyfile(SETTINGS, broken)
        else:
            SETTINGS.replace(broken)
    except OSError:
        pass
    return broken.name


def whole_recipe(raw):
    """A generated file's recipe with every style value in it, or None if it can't be used."""
    try:
        recipe = {**PLAIN, **{k: v for k, v in raw.items() if v is not None}}
        clean_style(recipe)
        return recipe if isinstance(recipe["name"], str) and Path(recipe["base"]).name == recipe["base"] else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def usable_settings(data):
    """(the part of the settings the picker can work with, whether that is all of it)."""
    number = lambda v: isinstance(v, (int, float))
    kinds = {"favourites": list, "generated": dict, "presets": dict, "shot_scene": dict, "window": dict, "loadouts": dict,
             "main_weapons": list, "shot_pair": int, "saves": int, "background": str}
    good = {k: v for k, v in data.items() if k not in kinds or isinstance(v, kinds[k])}
    inside = {
        "favourites": lambda v: [n for n in v if isinstance(n, str)],
        "generated": lambda v: {n: r for n, raw in v.items() if n.startswith(GEN_PREFIX) and Path(n).name == n and (r := whole_recipe(raw))},
        "shot_scene": lambda v: {n: s for n, s in v.items() if isinstance(s, list) and len(s) == 2 and all(map(number, s))},
        "loadouts": lambda v: {n: rows for n, rows in v.items() if isinstance(rows, dict) and all(isinstance(p, str) for p in rows.values())}}
    complete = len(good) == len(data)
    for key, keep in inside.items():
        if key in good:
            before = len(good[key])
            good[key] = keep(good[key])
            complete = complete and len(good[key]) == before
    return good, complete


def load_settings():
    """The saved settings. A file that is not valid JSON is put aside, never overwritten; values of the
    wrong kind are left out (with a copy of the file kept), so one typo loses nothing for good."""
    global SETTINGS_PROBLEM
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("not a list of settings")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        SETTINGS_PROBLEM = f"crosshair_picker.json couldn't be read ({err}); it was kept as {put_aside(copy=False)}. Started with defaults."
        return {}
    good, complete = usable_settings(data)
    if not complete:
        SETTINGS_PROBLEM = f"Parts of crosshair_picker.json couldn't be used and were left out. The file was kept as {put_aside(copy=True)}."
    return good


STYLE_KEY = "crosshair-picker-style"  # generated files carry their recipe, so a lost settings file can be rebuilt


def save_generated(im, target, base, style):
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text(STYLE_KEY, json.dumps({"base": base, **style, "drawn": DRAWN}))
    im.save(target, pnginfo=info)


def recipe_of(path):
    """The {"base", style...} a generated file was made with, from inside the file, or None."""
    try:
        with Image.open(path) as im:
            data = json.loads(im.text.get(STYLE_KEY, "null")) if hasattr(im, "text") else None
        if not isinstance(data, dict) or not data.get("base"):
            return None
        data.pop("drawn", None)  # about the file, not the look
        return data
    except (OSError, ValueError):
        return None


def mask_comments(text):
    """Blank out comments (same length) so commented-out tags are never matched."""
    return COMMENT.sub(lambda m: " " * len(m.group()), text)


def parse_slots(text):
    """Yield (id, slot, path); slot is "" for single-image weapons."""
    for m in ELEM.finditer(mask_comments(text)):
        if m.group(3) is None:
            p = PATH.search(m.group(2))
            yield m.group(1), "", unescape(p.group(1)) if p else ""
        else:
            for s in SUB.finditer(m.group(3)):
                yield m.group(1), s.group(1), unescape(s.group(2))


def set_path(text, cid, slot, value):
    masked = mask_comments(text)
    for m in ELEM.finditer(masked):
        if m.group(1) != cid:
            continue
        if slot:
            target = re.compile(rf'<{slot}\s+path="([^"]*)"').search(masked, m.start(3), m.end(3))
        else:
            target = PATH.search(masked, m.start(2), m.end(2))
        if target:
            a, b = target.span(1)
            return text[:a] + value + text[b:]
    raise ValueError(f"Crosshair {cid} {slot} not found in {XML.name}")


def open_rgba(path):
    with Image.open(path) as im:
        im.seek(0)
        return im.convert("RGBA")


@functools.lru_cache(maxsize=512)
def animated(path, _mtime):
    """True for a GIF with several pictures: the game plays it. It keeps its own look, because colour
    and glow need soft edges, which a GIF can't have."""
    if not path.lower().endswith(".gif"):
        return False
    try:
        with Image.open(path) as im:
            return getattr(im, "n_frames", 1) > 1
    except OSError:
        return False


def moving_picture(path, side, box):
    """An animated GIF for the page: every picture drawn like a still one, all cut to the same square."""
    with Image.open(path) as im:
        frames, times = [], []
        for i in range(im.n_frames):
            im.seek(i)
            frame = im.convert("RGBA")
            frames.append(enlarge(frame, side) if side >= 1.5 * max(frame.size) else on_screen(frame, side))
            times.append(max(20, im.info.get("duration") or 100))
    if box:
        reach = Image.new("L", frames[0].size, 0)
        for frame in frames:
            reach = ImageChops.lighter(reach, frame.getchannel("A"))
        frames = [thumb(frame, box, reach) for frame in frames]
    buf = io.BytesIO()
    frames[0].save(buf, "PNG", save_all=True, append_images=frames[1:], duration=times, loop=0, disposal=1, blend=0, compress_level=1)
    return buf.getvalue()


@functools.lru_cache(maxsize=512)
def source(path, _mtime):
    return open_rgba(path)


def png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def components(mask):
    """The separate connected parts of a boolean array, each as (ys, xs)."""
    mask = mask.copy()
    parts = []
    height, width = mask.shape
    for y, x in zip(*np.nonzero(mask)):
        if not mask[y, x]:
            continue
        stack, part = [(y, x)], []
        mask[y, x] = False
        while stack:
            cy, cx = stack.pop()
            part.append((cy, cx))
            for ny in range(max(0, cy - 1), min(height, cy + 2)):
                for nx in range(max(0, cx - 1), min(width, cx + 2)):
                    if mask[ny, nx]:
                        mask[ny, nx] = False
                        stack.append((ny, nx))
        parts.append(tuple(np.array(part).T))
    return parts


def lit_at(lit, ys, xs, spots):
    """Whether each spot of a part's box (0..1 down, 0..1 across) is lit."""
    return [bool(lit[ys.min() + round(np.ptp(ys) * fy), xs.min() + round(np.ptp(xs) * fx)]) for fy, fx in spots]


SIDES = ((0, .5), (1, .5), (.5, 0), (.5, 1))  # the middle of each side of the box
INNER = ((.3, .3), (.3, .7), (.7, .3), (.7, .7))  # between the middle and the corners
CORNERS = ((.1, .1), (.1, .9), (.9, .1), (.9, .9))


def kind_of(arr, solid):
    """The tab a crosshair belongs to, from its bright parts alone (dark rims and glow don't count).

    Sizes are in pixels of the game's square at 1440p (120), whatever the size of the picture.
    """
    alpha = arr[..., 3]
    bright = arr[..., :3].max(axis=2) >= 64
    lit = solid & bright if (solid & bright).sum() >= solid.sum() * 0.15 else solid
    if lit.sum() > 20000:
        return "Shapes"
    # Faint parts of their own (pellets, a thin ring) count too; faint light around a solid part is glow
    for ys, xs in components((alpha >= 32) & ~solid) if ((alpha >= 32) & ~solid).sum() <= 20000 else []:
        own = np.zeros_like(solid)
        own[ys, xs] = True
        near = np.zeros_like(solid)
        near[1:], near[:-1] = own[:-1], near[:-1] | own[1:]
        near[:, 1:], near[:, :-1] = near[:, 1:] | own[:, :-1], near[:, :-1] | own[:, 1:]
        if not (near & solid).any():
            lit = lit | (own & bright & (alpha >= alpha[ys, xs].max() * 0.6))
    unit = 120 / max(alpha.shape)
    mid = [(n - 1) / 2 for n in alpha.shape]
    dots, bars, others, diagonal, pts = 0, [], 0, 0, []
    for ys, xs in components(lit):
        if len(xs) * unit ** 2 < 0.8:
            continue  # a speck
        y, x = (ys - mid[0]) * unit, (xs - mid[1]) * unit
        pts.append((y, x))
        h, w = np.ptp(y) + unit, np.ptp(x) + unit
        cy, cx = y.mean(), x.mean()
        turn = 0.5 * math.atan2(2 * ((y - cy) * (x - cx)).mean(), ((x - cx) ** 2).mean() - ((y - cy) ** 2).mean())
        along = (x - cx) * math.cos(turn) + (y - cy) * math.sin(turn)
        across = (y - cy) * math.cos(turn) - (x - cx) * math.sin(turn)
        long, wide = np.ptp(along) + unit, np.ptp(across) + unit
        area = len(x) * unit ** 2
        if long >= 1.8 * wide and wide <= 5.5 and area >= 0.6 * long * wide:
            bars.append((turn, cy, cx))
        elif max(h, w) <= 18 and max(h, w) <= 1.45 * min(h, w) and area >= 0.5 * h * w and all(lit_at(lit, ys, xs, SIDES + INNER)):  # not a small plus, X or corner
            dots += 1
        elif max(h, w) <= 1.3 * min(h, w) and not any(lit_at(lit, ys, xs, SIDES)) and all(lit_at(lit, ys, xs, CORNERS + INNER)):
            diagonal += 1
            others += 1
        else:
            others += 1
    if not pts:
        return "Shapes"
    y, x = np.concatenate([p[0] for p in pts]), np.concatenate([p[1] for p in pts])
    r = np.hypot(y, x)
    far = r.max()
    if dots == 1 and not bars and not others:
        return "Dots"
    # Lines: nothing but straight strokes in one direction (dots may go with them)
    if bars and not others and all(abs(math.sin(t - bars[0][0])) < 0.2 for t, _, _ in bars):
        return "Lines"
    # Circles: seen from the middle, the outline is equally far away in (almost) every direction
    way = (np.arctan2(y, x) * 18 / math.pi).round().astype(int) % 36
    reach = np.array([r[way == k].max() for k in set(way.tolist())])
    ring = float(np.median(reach))
    hollow = len(set(way[np.abs(r - ring * 0.65) <= ring * 0.1].tolist())) <= 20 or len(pts) > 2
    if ring >= 5 and hollow and (np.abs(reach - ring) <= 0.5 + ring * 0.03).sum() >= 26:
        return "Circles"
    if dots >= 2 and dots >= len(bars) and not others:
        return "Patterns"
    # Crosses, T and X: arms that go out from the middle
    arm = r > far * 0.45
    ay, ax = np.abs(y[arm]), np.abs(x[arm])
    thick = max(1.6, far * 0.3)
    if (np.minimum(ay, ax) <= thick).mean() >= 0.95:
        up, down = (-y).max(), y.max()
        left, right = (-x).max(), x.max()
        if min(left, right) > far * 0.4 and max(up, down) > far * 0.3:
            return "Crosses" if min(up, down) > 0.45 * max(up, down) else "T / X"
    if diagonal == 1 and len(pts) == 1:
        return "T / X"
    if len(bars) == 4 and (np.abs(ay - ax) <= 1.5 * thick).mean() >= 0.95:
        return "T / X"
    return "Shapes"


def trimmed_hash(mask_or_alpha):
    """Identity of a shape. The canvas counts: on another canvas the same pixels are another size in game."""
    ys, xs = np.nonzero(mask_or_alpha)
    if not len(xs):
        return "empty"
    part = mask_or_alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return hashlib.md5(str((mask_or_alpha.shape, part.shape)).encode() + part.tobytes()).hexdigest()


def analyse(im):
    """Facts about a crosshair's visible shape, used to sort and group the pictures.

    The solid part is what counts: soft glow around it is ignored. "shown" is the
    share of the game's fixed square it fills, "max_scale" the largest size that
    still fits in that square.
    """
    arr = np.asarray(im)
    alpha = arr[..., 3]
    top = int(alpha.max())
    facts = {"shown": 0.0, "max_scale": 300, "canvas": max(alpha.shape), "ink": 0, "kind": "Shapes", "two_tone": False,
             "white": False, "shape": trimmed_hash(alpha), "solid": "empty"}
    if not top:
        return facts
    # Soft glow means lots of faint pixels: then only the near-opaque core counts. Without
    # glow, half-transparent lines are part of the shape.
    firm = alpha >= max(40, top * 0.4)
    faint = int(((alpha > 0) & ~firm).sum())
    solid = alpha >= max(40, top * 0.85) if faint > firm.sum() else firm
    facts["solid"] = trimmed_hash(solid)
    ys, xs = np.nonzero(solid)
    dy, dx = ys - (alpha.shape[0] - 1) / 2, xs - (alpha.shape[1] - 1) / 2
    extent = int(max(np.abs(dy).max(), np.abs(dx).max())) * 2 + 1
    facts["shown"] = extent / max(alpha.shape)
    facts["max_scale"] = max(100, min(300, 5 * int(20 * min(alpha.shape) / extent)))
    facts["ink"] = int(len(xs))
    facts["kind"] = kind_of(arr, solid)

    visible = arr[alpha >= 128]
    if len(visible):
        rgb = visible[:, :3] / 255
        value = rgb.max(axis=1)
        lit = rgb[value >= 0.25]
        if len(lit):
            lit_value = lit.max(axis=1)
            sat = (lit_value - lit.min(axis=1)) / np.maximum(lit_value, 1e-6)
            coloured = float((sat > 0.25).mean())
            facts["two_tone"] = 0.12 < coloured < 0.88
            facts["white"] = float(((lit_value > 0.8) & (sat <= 0.2)).mean()) > 0.3
    return facts


def analysis_key():
    """Changes whenever the code that analyses images changes: then the cache is not used."""
    import inspect
    try:
        code = "".join(inspect.getsource(f) for f in (analyse, kind_of, components, lit_at, trimmed_hash))
    except (OSError, TypeError):
        return "unknown"
    return hashlib.md5(code.encode()).hexdigest()


def load_analysis():
    """Facts about each crosshair image from the last start, so a start needs not read them all again."""
    try:
        data = json.loads((DATA_DIR / "analysis.json").read_text(encoding="utf-8"))
        return data["files"] if data.get("key") == analysis_key() else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_analysis(files):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        write_atomic(DATA_DIR / "analysis.json", json.dumps({"key": analysis_key(), "files": files}))
    except OSError:
        pass  # only makes the next start slower


def thumb(im, box, reach=None):
    """Square picture around the crosshair's centre: real pixels if it fits, shrunk only if it doesn't."""
    alpha = np.asarray(reach or im.getchannel("A"))  # reach: where any picture of an animation has something
    ys, xs = np.nonzero(alpha > 40)
    if not len(xs):
        return Image.new("RGBA", (box, box), (0, 0, 0, 0))
    half = int(np.ceil(max(np.abs(xs - (im.width - 1) / 2).max(), np.abs(ys - (im.height - 1) / 2).max()))) + 1
    cx, cy = im.width // 2, im.height // 2
    if 2 * half <= box:
        return im.crop((cx - box // 2, cy - box // 2, cx - box // 2 + box, cy - box // 2 + box))
    return im.crop((cx - half, cy - half, cx + half, cy + half)).resize((box, box), Image.LANCZOS)


def on_screen(im, side):
    """The image as the game draws it: stretched to its fixed square with mipmaps (trilinear filtering).

    Each mip level is the 2x2 average of the one above; every screen pixel blends bilinear lookups
    in the two levels around the shrink factor. Works on premultiplied colour, like the GPU.
    """
    if im.size == (side, side):
        return im
    level = im.convert("RGBa")

    def lookup(src):
        sx, sy = src.width / side, src.height / side
        # no offset: Pillow already maps pixel centres, and a screenshot confirms the centre stays the centre
        return np.asarray(src.transform((side, side), Image.AFFINE, (sx, 0, 0, 0, sy, 0),
                                        resample=Image.BILINEAR), dtype=np.float32)

    lod = max(0.0, math.log2(max(level.size) / side))
    for _ in range(int(lod)):
        level = level.reduce(2)
    out = lookup(level)
    frac = lod - int(lod)
    if frac > 1e-6 and min(level.size) > 1:
        out = out * (1 - frac) + lookup(level.reduce(2)) * frac
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGBa").convert("RGBA")


def enlarge(im, side):
    """The image drawn larger than it is, for the tiles: smooth outlines instead of magnified pixel steps.

    Blurs the steps away, then pulls every pixel back towards the darkest or brightest value around it.
    Edges get crisp again, while soft gradients (fades, glows) stay as they are.
    """
    bounds = im.getchannel("A").getbbox()
    if not bounds:
        return Image.new("RGBA", (side, side), (0, 0, 0, 0))
    k = side / max(im.size)  # enlarged pixels per pixel
    # only the part with something in it, centred, so that it stays exactly in place
    half = max(im.width / 2 - bounds[0], bounds[2] - im.width / 2, im.height / 2 - bounds[1], bounds[3] - im.height / 2)
    part = min(side, 2 * math.ceil((half + 2) * k) + side % 2)
    left, top = im.width / 2 - part / k / 2, im.height / 2 - part / k / 2
    channels, done = im.convert("RGBa").split(), {}
    near = 2 * max(1, round(k * 0.75)) + 1

    def smooth(channel):
        key = channel.tobytes()  # white and grey pictures: three times the same
        if key not in done:
            big = channel.transform((part, part), Image.AFFINE, (1 / k, 0, left, 0, 1 / k, top), resample=Image.BICUBIC)
            low = np.asarray(big.filter(ImageFilter.MinFilter(near)), dtype=np.float32)
            high = np.asarray(big.filter(ImageFilter.MaxFilter(near)), dtype=np.float32)
            soft = np.asarray(big.filter(ImageFilter.GaussianBlur(k * 0.55)), dtype=np.float32)
            share = np.clip((soft - low) / np.maximum(high - low, 1), 0, 1)
            done[key] = low + np.clip((share - 0.5) * 3 + 0.5, 0, 1) * (high - low)
        return done[key]

    alpha = smooth(channels[3])
    out = np.dstack([np.minimum(smooth(c), alpha) for c in channels[:3]] + [alpha])
    drawn = Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGBa").convert("RGBA")
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(drawn, ((side - part) // 2, (side - part) // 2))
    return square


def edge_fade(size, width):
    """Mask that fades out at the image border, so a glow never ends in a hard straight line."""
    x = np.minimum(np.arange(size[0]), np.arange(size[0])[::-1])
    y = np.minimum(np.arange(size[1]), np.arange(size[1])[::-1])
    ramp = np.clip(np.minimum.outer(y, x) / max(1, width), 0, 1)
    return Image.fromarray((ramp * 255).astype(np.uint8), "L")


def scene_stats(path):
    """[brightness 0-255, busyness] of the piece of a screenshot that the preview shows.

    Busyness is the mean brightness step between neighbouring pixels: low means a calm area
    (wall, sky) where a crosshair stands out.
    """
    with Image.open(path) as im:
        im.draft("L", (im.width // 8, im.height // 8))
        im = im.convert("L")
        w, h = im.size
        a = np.asarray(im.crop((int(w * 0.63), int(h * 0.35), int(w * 0.83), int(h * 0.59))), dtype=np.float32)
    busy = (np.abs(np.diff(a, axis=0)).mean() + np.abs(np.diff(a, axis=1)).mean()) / 2
    return [round(float(a.mean()), 1), round(float(busy), 2)]


def change_lines(src, line):
    """Lines and dots `line` screen pixels thicker (or thinner when negative), in their own colour.

    The light part grows or shrinks by whole pixels, so edges stay crisp: half of `line` on every
    side, and for odd values the extra pixel on the right and bottom (at most half a pixel off
    the centre, the same as any odd-sized shape). A dark rim it had is drawn again around the new
    shape, as thin as before.
    """
    if not line:
        return src
    a = np.asarray(src).astype(np.float32)
    alpha, value = a[..., 3] / 255, a[..., :3].max(axis=2)
    core = alpha * np.clip((value - 40) / 60, 0, 1)          # the lit part (same idea as `lit` below)
    rim = np.clip(alpha - core, 0, 1)
    if core.max() < 0.05:
        return src
    full = core >= 0.98                                       # its colour: from fully lit pixels, not the edges
    if not full.any():
        full = core >= np.percentile(core[core > 0], 90)
    rgb = np.median(a[..., :3][full], axis=0)
    n, grow = abs(line), line > 0
    shape = Image.fromarray((core * 255).round().astype(np.uint8), "L")
    if n // 2:
        shape = shape.filter((ImageFilter.MaxFilter if grow else ImageFilter.MinFilter)(2 * (n // 2) + 1))
    new_core = np.asarray(shape).astype(np.float32) / 255
    if n % 2:  # the odd pixel: right and bottom
        moved = [new_core, np.roll(new_core, 1, 1), np.roll(new_core, 1, 0), np.roll(np.roll(new_core, 1, 0), 1, 1)]
        new_core = np.max(moved, axis=0) if grow else np.min(moved, axis=0)
    h, w = new_core.shape
    rim_a = np.zeros_like(new_core)
    if rim.sum() > 0.1 * core.sum():                          # it had a dark rim: keep one, 1 px wide
        strength = float(np.percentile(rim[rim > 0.2], 90)) if (rim > 0.2).any() else 0.8
        grown = np.asarray(Image.fromarray((new_core * 255).round().astype(np.uint8), "L")
                           .filter(ImageFilter.MaxFilter(3))).astype(np.float32) / 255
        rim_a = grown * strength
    out_a = new_core + rim_a * (1 - new_core)                 # light core over the black rim
    out = np.zeros((h, w, 4), np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(out_a > 0, new_core / out_a, 0)
    out[..., :3] = rgb * share[..., None]
    out[..., 3] = out_a * 255
    return Image.fromarray(np.clip(out, 0, 255).round().astype(np.uint8), "RGBA")


def make_variant(src, colour, keep_dark=True, glow=0, strength=60, outline=0, glow_colour=None, scale=100, line=0, neon=0):
    """Recolour a crosshair (colour None keeps its own colours), optionally adding a glow, a black outline and resizing.

    Brightness is kept, so white becomes the new colour and anti-aliased edges
    stay smooth. The canvas never changes (see SCREEN_SHARE): the crosshair is
    resized inside it, around its centre, and effects stay inside it too.
    The glow is a tight blur plus a wide faint one, which gives the long soft
    tail of the hand-made glow crosshairs. glow_colour defaults to the colour.
    outline is in pixels of src: generated files start from the game's square, so on screen.
    """
    canvas = src.size
    if scale != 100:
        size = (max(1, round(src.width * scale / 100)), max(1, round(src.height * scale / 100)))
        resized = src.resize(size, Image.NEAREST if scale % 100 == 0 else Image.LANCZOS)
        src = Image.new("RGBA", canvas, (0, 0, 0, 0))
        src.paste(resized, ((canvas[0] - size[0]) // 2, (canvas[1] - size[1]) // 2))
    src = change_lines(src, line)
    r, g, b, a = src.split()
    if colour is None:
        img, lit = src, Image.new("L", src.size, 255)
        solid = a.point(lambda v: 255 if v >= 128 else 0)
        glow_rgb = tuple(int(v) for v in ImageStat.Stat(src.convert("RGB"), solid).mean) if solid.getbbox() else (255, 255, 255)
    else:
        glow_rgb = tuple(colour)
        value = ImageChops.lighter(ImageChops.lighter(r, g), b)
        tinted = Image.merge("RGBA", [value.point(lambda v, c=c: v * c // 255) for c in colour] + [a])
        if keep_dark:
            lit = value.point(lambda v: 255 if v >= 64 else 0)
            img = Image.composite(tinted, src, lit)
        else:
            img, lit = tinted, Image.new("L", src.size, 255)
    if glow_colour:
        glow_rgb = tuple(glow_colour)
    unit = max(canvas) / EFFECT_CANVAS  # effects look the same on every canvas size
    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    if glow and neon in NEON:
        img = neon_glow(img, lit, glow_rgb, NEON[neon], max(canvas) / 120, out)
    elif glow:
        mask = ImageChops.multiply(a, lit)
        inner = mask.filter(ImageFilter.GaussianBlur(glow * unit)).point(lambda v: min(255, v * strength // 20))
        outer = mask.filter(ImageFilter.GaussianBlur(glow * 3 * unit)).point(lambda v: min(255, v * strength // 40))
        mask = ImageChops.multiply(ImageChops.add(inner, outer), edge_fade(canvas, max(canvas) // 10))
        out.alpha_composite(Image.merge("RGBA", [Image.new("L", canvas, c) for c in glow_rgb] + [mask]))
    if outline:
        grown = grow_round(img.getchannel("A"), outline)
        black = Image.new("L", canvas, 0)
        out.alpha_composite(Image.merge("RGBA", [black, black, black, grown]))
    out.alpha_composite(img)
    return out


def grow_round(alpha, n):
    """alpha (an "L" image) grown by n pixels on every side with round corners, so round dots get a round edge.

    Exactly n pixels along the axes, like a square grow, but the corners follow a circle of radius n
    (with soft edges) instead of filling up into a box.
    """
    a = np.asarray(alpha).astype(np.float32)
    h, w = a.shape
    pad = np.pad(a, n + 1)
    out = a.copy()
    for dy in range(-n, n + 1):
        for dx in range(-n, n + 1):
            weight = min(1.0, max(0.0, n + 1 - math.hypot(dx, dy)))
            if weight and (dx or dy):
                out = np.maximum(out, pad[n + 1 + dy:n + 1 + dy + h, n + 1 + dx:n + 1 + dx + w] * weight)
    return Image.fromarray(out.round().astype(np.uint8), "L")


def neon_glow(img, lit, glow_rgb, recipe, px, out):
    """Neon: draws the light into out (under everything) and returns img with a hotter core and a softer dark rim.

    px: canvas pixels per screen pixel at 1440p, so the light reaches as far on every canvas.
    """
    arr = np.asarray(img).astype(np.float32)
    alpha = arr[..., 3] / 255
    light = alpha * (np.asarray(lit).astype(np.float32) / 255)   # the lit part; the rest of alpha is the dark rim
    dark = 1.0
    for radius, gain in recipe["layers"]:
        blurred = np.asarray(Image.fromarray((light * 255).astype(np.uint8), "L").filter(
            ImageFilter.GaussianBlur(radius * px))).astype(np.float32) / 255
        dark *= 1 - np.clip(blurred * gain, 0, 1)
    shine = (1 - dark) * np.asarray(edge_fade(img.size, max(img.size) // 10)).astype(np.float32) / 255
    out.alpha_composite(Image.merge("RGBA", [Image.new("L", img.size, c) for c in glow_rgb]
                                    + [Image.fromarray((shine * 255).round().astype(np.uint8), "L")]))
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(alpha > 0, light / alpha, 0)              # how much of a pixel is light (edges: partly)
    sat = recipe.get("sat", 0)  # the core pulled towards the glow's own tone: stronger colour without more light outside
    arr[..., :3] += (np.array(glow_rgb, np.float32) - arr[..., :3]) * sat * share[..., None]
    arr[..., :3] += (255 - arr[..., :3]) * recipe["hot"] * share[..., None]
    arr[..., 3] = (light + (alpha - light) * recipe["rim"]) * 255  # the rim fades: same colour, less of it
    return Image.fromarray(arr.round().clip(0, 255).astype(np.uint8), "RGBA")


def render_style(src, style):
    return make_variant(src, style["colour"], True, style["glow"], style["strength"], style["outline"],
                        style.get("glow_colour"), style.get("scale", 100), style.get("line") or 0, style.get("neon") or 0)


def line_range(src, scale=100, upto=None):
    """Thinnest and thickest Line setting that keeps the crosshair's shape: no gap closes, no part
    merges into another or vanishes, and -1 only where the lines keep most of their area.

    src is the crosshair as the game shows it; scale as in make_variant (smaller means narrower gaps).
    upto: only check the way to this one setting (quicker; the other end of the range is then 0).
    """
    def lit(line):
        a = np.asarray(make_variant(src, None, scale=scale, line=line)).astype(np.float32)
        return a[..., 3] / 255 * np.clip((a[..., :3].max(axis=2) - 40) / 60, 0, 1) > 0.25

    def shape(mask):  # parts, holes, area
        ys, xs = np.nonzero(mask)
        if not len(xs):
            return 0, 0, 0
        box = np.pad(mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1], 1)
        return len(components(box)), len(components(~box)) - 1, len(xs)

    before = shape(lit(0))
    if not before[2]:
        return 0, 0
    thickest = 0
    for n in range(1, LINE_MAX + 1 if upto is None else max(0, upto) + 1):
        if shape(lit(n))[:2] != before[:2]:
            break
        thickest = n
    if upto is not None and upto >= 0:
        return 0, thickest
    thin = shape(lit(-1))
    return (-1 if thin[:2] == before[:2] and thin[2] >= 0.4 * before[2] else 0), thickest


def glow_name(style):
    """"dark blue glow", or "glow" for a tone of your own."""
    tone = tuple(style.get("glow_colour") or style.get("colour") or ())
    name = next((n for n, rgb in GLOWS + [c for c in COLOURS if c[1]] + OLD_GLOWS if rgb == tone), None)
    return f"{name} glow" if name else "glow"


def style_label(style):
    """The look in the words of the page's buttons: "Dark blue · Strong glow · Thin edge · 120% · Thicker"."""
    name = style.get("name") or "original"
    base = name[:-5] if name.endswith(" glow") else name
    scale, line = style.get("scale", 100), style.get("line") or 0
    words = []
    if style["colour"]:
        words.append("Own colour" if re.fullmatch(r"[0-9a-f]{6}", base) else base[:1].upper() + base[1:])
    elif style["glow"] or style["outline"] or scale != 100 or line:
        words.append("Original colours")
    if style["glow"]:
        strength = style.get("strength", GLOW_STRENGTH)
        level = "Max" if style.get("neon") == 2 or strength >= 220 else "Strong" if style.get("neon") or strength >= 120 else "Soft"
        tone = glow_name(style)
        tone = tone[:-5] if tone.endswith(" glow") else ""
        words.append(f"{level} glow" if not tone or tone == base else f"{level} {tone} glow")
    if style["outline"]:
        words.append("Thin edge" if style["outline"] == 1 else "Thick edge")
    if scale != 100:
        words.append(f"{scale}%")
    if line:
        words.append({-1: "Thinner", 1: "Thicker"}.get(line, f"{line:+d} px"))
    return " · ".join(words)


COLOUR_WORDS = re.compile(r"\b(white|weiss|weis|black|schwarz|colou?r(ed)?|red|rot|blue|blau|green|gruen|pink)\b", re.I)


def crosshair_name(path):
    """"maxz_white.png" -> "Maxz": a file name for people, without colour words (the colour is set apart)."""
    words = re.sub(r"[_-]+", " ", re.sub(r"^(os|anim)_", "", Path(path).stem, flags=re.I)).strip()
    cleaned = re.sub(r"\s+", " ", COLOUR_WORDS.sub("", words)).strip()
    words = cleaned or words
    return words[:1].upper() + words[1:]


def is_plain(style):
    return not style_label(style)


def gen_name(base, style):
    key = {"base": base, "render": RENDER, **{k: v for k, v in style.items() if k not in ("line", "neon") or v}}  # 0: names as before
    digest = hashlib.md5(json.dumps(key, sort_keys=True).encode()).hexdigest()[:6]
    stem = Path(base).stem.removeprefix(GEN_PREFIX)
    return f"{GEN_PREFIX}{stem}_{style['name'].replace(' ', '-')}_{digest}.png"


def clean_style(raw):
    """A safe style from what the page sent: its name ends up in a file name."""

    def rgb(value):
        if not value or len(value) != 3:
            return None
        return [max(0, min(255, int(v))) for v in value]

    def number(key, lo, hi):
        return max(lo, min(hi, int(raw.get(key, PLAIN[key]))))

    colour = rgb(raw.get("colour"))
    if colour:
        name = re.sub(r"[^a-zA-Z0-9 _-]", "", str(raw.get("name") or ""))[:24] or "%02x%02x%02x" % tuple(colour)
    else:
        name = "original"
    return {"colour": colour, "name": name, "glow": number("glow", 0, 12), "strength": number("strength", 10, 400),
            "outline": number("outline", 0, 3), "glow_colour": rgb(raw.get("glow_colour")),
            "scale": number("scale", 25, 400), "line": number("line", -1, 4), "neon": number("neon", 0, 2)}


class Picker:
    """All state and file work behind the page. Every public method is safe to call from any thread."""

    def __init__(self):
        self.lock = threading.RLock()
        self.settings = {"favourites": [], "generated": {}, **load_settings()}
        self.rev = 0
        self.tiles_rev = 0
        self.undo_stack = []
        self.backed_up = False
        self.message = HINT
        self.saved = False
        self.last_rows = set()  # the weapons the status line talks about
        old_removed = IMG_DIR / "_aussortiert"
        if old_removed.is_dir() and not (IMG_DIR / REMOVED).exists():
            try:
                old_removed.rename(IMG_DIR / REMOVED)
            except OSError:
                pass
        if not (writable(XML.parent) and writable(IMG_DIR)):
            self.message = NOT_WRITABLE
        if SETTINGS_PROBLEM:
            self.message = SETTINGS_PROBLEM
        self.rows = {}  # iid -> {"weapon", "path", "main"}, in display order
        self.selected = []
        self.info = {}  # image file name -> facts
        self.line_ranges = {}  # (base, scale, side, file version, upto) -> (thinnest, thickest) Line setting
        self.analysed = load_analysis()  # image file name -> facts as analyse() found them
        self.tiles = []
        self.members = {}  # shape -> file names
        self.folder_stamp = None
        self.xml_mtime = None
        self.images = OrderedDict()  # finished pictures for the page
        self.screens = OrderedDict()  # crosshairs at the size of the game's square or a tile (screen_picture)
        self.dark_scenes, self.medium_scenes = [], []  # calm backgrounds, filled by sort_scenes
        self.shots = sorted((p for p in SHOT_DIR.iterdir() if p.suffix.lower() in SHOT_EXTS),
                            key=lambda p: p.stat().st_mtime, reverse=True) if SHOT_DIR.is_dir() else []
        self.game_height, self.height_source = 1080, "a guess"
        heights = []
        for shot in self.shots[:12]:  # the recent screenshots tell the resolution the game runs at
            try:
                with Image.open(shot) as im:
                    if im.height >= 720:  # smaller ones were taken in a window
                        heights.append(im.height)
            except OSError:
                pass
        if heights:
            self.game_height = max(set(heights), key=lambda h: (heights.count(h), -heights.index(h)))
            self.height_source = "your screenshots"
        else:  # no screenshots yet: the game runs full screen, so at the screen's height
            try:
                self.game_height = max(600, ctypes.windll.user32.GetSystemMetrics(1)) or 1080
                self.height_source = "your screen"
            except (AttributeError, OSError):
                pass
        self.detected_height = self.game_height
        chosen = self.settings.get("game_height")
        if isinstance(chosen, int) and 480 <= chosen <= 4320:  # set in Settings: the game runs at another resolution
            self.game_height = chosen
        self.side = round(self.game_height / SCREEN_SHARE)
        # Backgrounds for the preview: players from TARGETS, otherwise calm spots (see sort_scenes).
        self.shot_pair = int(self.settings.get("shot_pair", 0))
        have = {p.name for p in self.shots}
        self.targets = {f"{n}#{i}": (x, y) for i, (n, x, y) in enumerate(TARGETS) if n in have}
        self.refresh()
        self.migrate_generated()
        self.redraw_for_resolution()
        self.selected = list(self.rows)[:1]
        threading.Thread(target=self.sort_scenes, daemon=True).start()  # last: it saves the settings too

    def redraw_for_resolution(self):
        """Draw the files in use (also in loadouts and undo steps) again if they are out of date: the game runs at another
        resolution now, their base image was improved, or the picker draws better than back then."""
        gen = self.settings["generated"]
        in_use = {row["path"] for row in self.rows.values()}
        in_use |= {name for rows in self.settings.get("loadouts", {}).values() for name in rows.values()}
        in_use |= {name for step in self.undo_stack if isinstance(step, str) for _, _, name in parse_slots(step)}
        for name in in_use:
            if name.startswith(GEN_PREFIX) and name not in gen and (recipe := whole_recipe(recipe_of(IMG_DIR / name))):
                gen[name] = {"render": RENDER, **recipe}
            style = gen.get(name)
            if not style or not (IMG_DIR / style["base"]).is_file() or drawn_for(IMG_DIR / name, IMG_DIR / style["base"], self.side):
                continue
            try:
                full = {k: style.get(k, v) for k, v in PLAIN.items()}
                save_generated(render_style(on_screen(open_rgba(IMG_DIR / style["base"]), self.side), full), IMG_DIR / name, style["base"], full)
            except (OSError, ValueError):
                traceback.print_exc()

    def migrate_generated(self):
        """Older files grew their canvas for size and glow, which the game then shrank back into its square.

        Their size setting becomes what the game really showed, so nothing jumps when they are edited.
        """
        changed = False
        for gen in self.settings["generated"].values():
            if gen.get("render") == RENDER:
                continue
            changed = True
            if "render" not in gen:  # made before the fixed square was known
                drawn = self.info.get(gen["base"], {}).get("canvas", EFFECT_CANVAS) * gen.get("scale", 100) / 100
                pad = max(gen.get("glow", 0) * 9, gen.get("outline", 0) + 1 if gen.get("outline") else 0)
                gen["scale"] = max(25, 5 * round(20 * drawn / (drawn + 2 * pad)))
            gen["render"] = RENDER
        if changed:
            self.save_settings()

    # ---------- reading the folder and the XML ----------

    def refresh(self):
        """Pick up changes made outside the picker (edited XML, new or removed images)."""
        with self.lock:
            stamp = self.folder_signature()
            if stamp != self.folder_stamp:
                self.folder_stamp = stamp
                self.scan_images()
                self.tiles_rev += 1
                self.rev += 1
            mtime = XML.stat().st_mtime_ns
            if mtime != self.xml_mtime:
                if self.xml_mtime is not None:  # changed outside the picker: undoing to an old text would lose that
                    self.undo_stack = [s for s in self.undo_stack if isinstance(s, tuple)]
                self.load_xml()
                self.rev += 1

    @staticmethod
    def folder_signature():
        with os.scandir(IMG_DIR) as entries:
            return sorted((e.name, e.stat().st_mtime_ns) for e in entries
                          if e.is_file() and Path(e.name).suffix.lower() in EXTS and not e.name.startswith(GEN_PREFIX))

    def scan_images(self):
        """Read new or changed images and work out which pictures the grid shows (one per shape)."""
        known, fresh = self.analysed, {}
        for name, mtime in self.folder_stamp:
            if name in known and known[name]["v"] == mtime:
                fresh[name] = known[name]
                continue
            try:
                fresh[name] = {**analyse(source(str(IMG_DIR / name), mtime)), "name": name, "v": mtime}
            except Exception:
                continue  # unreadable file: not offered
        if fresh != known:
            self.analysed = fresh
            save_analysis(fresh)
        info = {name: dict(f) for name, f in fresh.items()}
        # Baked-in glow versions count as their plain shape: the colour row makes those now.
        plain = {f["solid"]: f["shape"] for n, f in info.items() if "glow" not in n.lower()}
        for n, f in info.items():
            if "glow" in n.lower():
                f["shape"] = plain.get(f["solid"], f["shape"])
            moves = animated(str(IMG_DIR / n), f["v"])
            if moves or n.lower().startswith("os_"):  # never folded together: animations may start alike
                f["kind"], f["shape"] = "Animated" if moves else "OS", "own:" + n
        self.info = info
        self.members = {}
        for f in info.values():
            self.members.setdefault(f["shape"], []).append(f)
        tiles = []
        for shape, group in self.members.items():
            plain_files = [f for f in group if not f["two_tone"]]
            # the file shown for a shape: prefer the white version with a clean name
            rep = min(plain_files or group, key=lambda f: (not f["white"], bool(COPY_HINT.search(f["name"])),
                                                           len(f["name"]), f["name"].lower()))
            search = " ".join(f["name"].lower() for f in group)
            tiles.append({"name": rep["name"], "kind": rep["kind"], "shape": shape, "extra": False, "search": search, "title": crosshair_name(rep["name"]),
                          "v": rep["v"], "shown": rep["shown"], "ink": rep["ink"]})
            # Hand-made two-colour art can't be made with the colour row, so it keeps its own picture.
            for f in group:
                if f["two_tone"] and f is not rep:
                    tiles.append({"name": f["name"], "kind": f["kind"], "shape": shape, "extra": True, "search": f["name"].lower(), "title": crosshair_name(f["name"]),
                                  "v": f["v"], "shown": f["shown"], "ink": f["ink"]})
        tiles.sort(key=lambda t: (t["shown"], t["ink"], t["name"].lower()))
        # Look-alikes: the same design for another field of view. They sit together behind one tile
        # (the 75 FOV one if there is one) that the page can open.
        families = {}
        for t in tiles:
            key = FAMILY.sub("", Path(t["name"]).stem.lower())
            if key != Path(t["name"]).stem.lower() and not t["extra"]:
                families.setdefault(key, []).append(t)
        order = {id(t): i for i, t in enumerate(tiles)}
        for members in families.values():
            if len(members) < 2:
                continue
            lead = min(members, key=lambda t: ("75fov" not in t["name"].lower(), order[id(t)]))
            for t in members:
                t["family"] = lead["name"]
                t["kind"] = lead["kind"]  # one tab for all of them
                t["lead"] = t is lead
                t["fov"] = (FAMILY.search(Path(t["name"]).stem.lower()).group(1) + "°") if FAMILY.search(Path(t["name"]).stem.lower()) else ""
        place = {}
        for t in tiles:  # members right after their lead tile
            lead = t.get("family")
            place[id(t)] = (order[id(next(x for x in tiles if x["name"] == lead))] if lead else order[id(t)], not t.get("lead", True), order[id(t)])
        tiles.sort(key=lambda t: place[id(t)])
        self.tiles = tiles

    def main_weapons(self):
        """The weapons on top of the list, in your order (Settings: drag them, or move them with the arrows)."""
        chosen = self.settings.get("main_weapons")
        if isinstance(chosen, list) and chosen and all(isinstance(c, str) for c in chosen):
            return chosen
        return list(MAIN_WEAPONS)

    def set_weapons(self, main=None, **_):
        """Put these weapons on top of the list, in this order; every other one goes under Other weapons."""
        with self.lock:
            known = {iid.split("|")[0] for iid in self.rows}
            main = [c for c in dict.fromkeys(str(c) for c in main or []) if c in known]
            if not main:
                raise UserError("Keep at least one weapon on top.")
            self.settings["main_weapons"] = main
            self.save_settings()
            self.load_xml()
            self.rev += 1

    def load_xml(self):
        self.xml_mtime = XML.stat().st_mtime_ns
        mains = self.main_weapons()
        rank = lambda s: mains.index(s[0]) if s[0] in mains else len(mains)
        rows = {}
        for cid, slot, path in sorted(parse_slots(read_xml()), key=rank):
            iid = f"{cid}|{slot}"
            if iid in rows or (cid in LINKED_ZOOM and slot == "secondary"):
                continue
            rows[iid] = {"weapon": NAMES.get(cid, cid) + SLOT_LABEL[slot], "path": path, "main": cid in mains}
        self.rows = rows
        self.selected = [i for i in self.selected if i in rows]

    def base_of(self, iid):
        """The shape image a weapon uses (the source of its generated file, if any)."""
        path = self.rows[iid]["path"]
        gen = self.settings["generated"].get(path)
        return gen["base"] if gen else path

    def style_of(self, iid):
        gen = self.settings["generated"].get(self.rows[iid]["path"])
        return {k: gen.get(k, v) for k, v in PLAIN.items()} if gen else dict(PLAIN)

    def readable(self, path):
        """"Dot pointers · pink, dark blue glow": a crosshair's name for people, as the page writes it."""
        gen = self.settings["generated"].get(path)
        name = crosshair_name(gen["base"] if gen else path)
        label = style_label({k: gen.get(k, v) for k, v in PLAIN.items()}) if gen else ""
        return f"{name} · {label}" if label else name

    def undo_info(self):
        """What Undo would do, for the page: its words, and the weapon and file it brings back (for the preview)."""
        if not self.undo_stack:
            return None
        step = self.undo_stack[-1]
        if isinstance(step, tuple):
            return {"text": f"Bring back {step[1][0][1].name}"}
        back = [(iid, path) for cid, slot, path in parse_slots(step)
                if (iid := f"{cid}|{slot}") in self.rows and self.rows[iid]["path"] != path]
        if not back:
            return {"text": "Undo the last change"}
        iid, path = back[0]
        more = f" (+{len(back) - 1} more)" if len(back) > 1 else ""
        return {"text": f"{self.rows[iid]['weapon']} back to {self.readable(path)}{more}", "id": iid, "path": path,
                "v": self.file_version(path), "look": self.readable(path) + more}

    def display(self, path):
        gen = self.settings["generated"].get(path)
        if not gen:
            return path
        label = style_label(gen)
        return f"{gen['base']} · {label}" if label else gen["base"]

    def fit_style(self, base, style):
        """The largest size is what still fits into the game's square; Line and outline stay where the shape keeps its gaps.
        Animated ones always keep their own look."""
        if animated(str(IMG_DIR / base), self.file_version(base)):
            return dict(PLAIN)
        scale = min(style["scale"], self.info.get(base, {}).get("max_scale", 300))
        line = style.get("line") or 0
        if line:  # only then: every tile preview comes through here, so only the one setting is checked
            thinnest, thickest = self.line_range(base, scale, line)
            line = max(thinnest, min(thickest, line))
        return {**style, "scale": scale, "line": line,
                "outline": min(OUTLINE_MAX, style.get("outline") or 0)}

    def line_range(self, base, scale, upto=None):
        """The Line settings this crosshair allows at this size; with upto only as far as that setting."""
        key = (base, scale, self.side, self.file_version(base))
        if key + (None,) in self.line_ranges:  # the whole range is known: no need to look at a part of it
            return self.line_ranges[key + (None,)]
        part = key + (upto,)
        if part not in self.line_ranges:
            try:
                self.line_ranges[part] = line_range(on_screen(open_rgba(IMG_DIR / base), self.side), scale, upto)
            except (OSError, ValueError):
                self.line_ranges[part] = (-1, LINE_MAX)
        return self.line_ranges[part]

    def file_version(self, name):
        try:
            return (IMG_DIR / name).stat().st_mtime_ns
        except OSError:
            return 0

    def state(self):
        with self.lock:
            weapons = []
            for iid, row in self.rows.items():
                base = self.base_of(iid)
                version = self.file_version(row["path"])
                weapons.append({"id": iid, "name": row["weapon"], "main": row["main"], "path": row["path"], "base": base, "title": crosshair_name(base),
                                "shape": self.info.get(base, {}).get("shape", ""), "style": self.style_of(iid),
                                "maxScale": self.info.get(base, {}).get("max_scale", 300),
                                "lineRange": self.line_range(base, self.fit_style(base, self.style_of(iid))["scale"])
                                if iid in self.selected[:1] else None,
                                "label": self.display(row["path"]), "missing": not version, "v": version})
            return {"rev": self.rev, "tilesRev": self.tiles_rev, "weapons": weapons, "selected": self.selected,
                    "tiles": [{**{k: t[k] for k in ("name", "title", "kind", "shape", "extra", "search", "v")},
                               **{k: t[k] for k in ("family", "lead", "fov") if k in t}} for t in self.tiles],
                    "favourites": self.settings["favourites"], "tab": self.settings.get("tab"), "tabs": TABS + [FAV_TAB],
                    "version": VERSION,
                    "colours": COLOURS, "looks": LOOKS, "glows": GLOWS, "glowSize": GLOW_SIZE, "glowStrength": GLOW_STRENGTH, "glowLevels": GLOW_LEVELS,
                    "renderKey": f"{RENDER}.{self.side}.{CODE}", "gameFolder": str(ROOT), "folderPicked": ROOT != APP_DIR, "gameHeight": self.game_height,
                    "detectedHeight": self.detected_height, "heightSource": self.height_source,
                    "heightChosen": bool(self.settings.get("game_height")), "boot": BOOT, "canUndo": bool(self.undo_stack), "undo": self.undo_info(), "loadouts": self.loadout_list(), "message": self.message,
                    "saved": self.saved, "shots": len(self.shots), **self.scene_names(),
                    "side": self.side, "toast": self.settings.get("toast", True),
                    "theme": self.settings.get("theme") if self.settings.get("theme") in THEMES else "night"}

    # ---------- changing things ----------

    def save_settings(self):
        try:
            write_atomic(SETTINGS, json.dumps(self.settings, indent=2))
        except OSError as err:
            self.message, self.saved = f"Couldn't save settings: {err}", False

    def realise(self, base, style):
        """File name the XML should use for base drawn in style (renders it if needed)."""
        style = self.fit_style(base, style)
        if is_plain(style):
            return base
        name = gen_name(base, style)
        target = IMG_DIR / name
        if not drawn_for(target, IMG_DIR / base, self.side):
            save_generated(render_style(on_screen(open_rgba(IMG_DIR / base), self.side), style), target, base, style)
        if name not in self.settings["generated"]:
            self.settings["generated"][name] = {"base": base, "render": RENDER, **style}
            self.save_settings()
        return name

    def write_changes(self, changes):
        """Apply {iid: file name} to the XML in one write (one undo step)."""
        old = read_xml()
        text = old
        for iid, name in changes.items():
            cid, slot = iid.split("|")
            text = set_path(text, cid, slot, escape(name))
            if cid in LINKED_ZOOM and slot == "primary":
                text = set_path(text, cid, "secondary", escape(name))
        if text != old:
            if not self.backed_up:
                if not ORIGINAL.exists():
                    shutil.copyfile(XML, ORIGINAL)
                shutil.copyfile(XML, BACKUP)
                self.backed_up = True
            write_xml(text)
            self.xml_mtime = XML.stat().st_mtime_ns
            self.undo_stack.append(old)
            self.settings["saves"] = self.settings.get("saves", 0) + 1  # see reload_hint
            changed = [iid for iid, name in changes.items() if self.rows[iid]["path"] != name]
            changed = changed or list(changes)
            first = next(iter(changes.values()))
            if len(changed) == 1:
                what = f"{self.rows[changed[0]]['weapon']} saved · {self.readable(first)}"
            else:
                gen = self.settings["generated"].get(first)
                look = style_label({k: gen.get(k, v) for k, v in PLAIN.items()}) if gen else "Original"
                what = f"{len(changed)} weapons saved · {look}"
            self.last_rows = set(changed)
            self.message, self.saved = f"{what}. " + self.reload_hint(), True
        for iid, name in changes.items():
            self.rows[iid]["path"] = name
        self.rev += 1

    def loadout(self, action=None, name=None, **_):
        """save: remember every weapon's crosshair as name; load: put them all back; delete: forget it."""
        with self.lock:
            self.refresh()
            loadouts = self.settings.setdefault("loadouts", {})
            name = re.sub(r"\s+", " ", str(name or "")).strip()[:30]
            if action == "save":
                if not name:
                    n = 1
                    while f"Loadout {n}" in loadouts:
                        n += 1
                    name = f"Loadout {n}"
                loadouts[name] = {iid: row["path"] for iid, row in self.rows.items()}
                self.save_settings()
                self.message, self.saved = f"Saved loadout {name}.", False
            elif action == "load":
                if name not in loadouts:
                    raise UserError("That loadout is gone.")
                wanted = {iid: path for iid, path in loadouts[name].items() if iid in self.rows}
                gen = self.settings["generated"]
                there = {}  # file in the loadout -> file to use now; missing ones are left out
                for path in set(wanted.values()):
                    if (IMG_DIR / path).is_file():
                        there[path] = path
                    elif path in gen and (IMG_DIR / gen[path]["base"]).is_file():  # a variant deleted since: drawn again from its recipe
                        there[path] = self.realise(gen[path]["base"], {k: gen[path].get(k, v) for k, v in PLAIN.items()})
                kept = [self.rows[iid]["weapon"] for iid, path in wanted.items() if path not in there]
                wanted = {iid: there[path] for iid, path in wanted.items() if path in there}
                if not wanted:
                    raise UserError("The crosshairs of that loadout are all gone from the crosshairs folder.")
                try:
                    self.write_changes(wanted)
                except PermissionError as err:
                    raise UserError(NOT_WRITABLE) from err
                except OSError as err:
                    raise UserError(f"Couldn't save: {err}") from err
                left_out = f" ({', '.join(kept)}: crosshair missing, not changed)" if kept else ""
                self.message = f"✓ Loadout {name}{left_out}. " + self.reload_hint()
            elif action == "delete":
                loadouts.pop(name, None)
                self.save_settings()
                self.message, self.saved = f"Deleted loadout {name}.", False
            self.rev += 1

    def loadout_list(self):
        """The saved loadouts for the page: name and a few of its pictures (main weapons first)."""
        out = []
        for name, rows in self.settings.get("loadouts", {}).items():
            mains = [rows[iid] for iid in self.rows if iid in rows and self.rows[iid]["main"]]
            out.append({"name": name, "paths": mains[:8], "v": [self.file_version(p) for p in mains[:8]],
                        "current": all(self.rows[i]["path"] == p for i, p in rows.items() if i in self.rows)})
        return out

    def set_game_height(self, height=None, **_):
        """The resolution the game runs at (its height), or None for the one found. Everything is drawn for it."""
        with self.lock:
            height = int(height) if height else None
            if height is not None and not 480 <= height <= 4320:
                raise UserError("That's not a screen height the picker knows.")
            if height:
                self.settings["game_height"] = height
            else:
                self.settings.pop("game_height", None)
            self.save_settings()
            self.game_height = height or self.detected_height
            self.side = round(self.game_height / SCREEN_SHARE)
            self.images.clear()
            self.screens.clear()
            self.line_ranges.clear()
            self.redraw_for_resolution()  # the crosshairs in use, drawn for the new size
            self.message, self.saved = f"Crosshairs are now drawn for {self.game_height}p. " + self.reload_hint(), True
            self.rev += 1

    def change_game_folder(self, **_):
        """Forget the Xero folder picked at the first start: the next start asks for it again."""
        with self.lock:
            try:
                GAME_FILE.unlink(missing_ok=True)
            except OSError as err:
                raise UserError(f"Couldn't forget the folder: {err}") from err
            self.message, self.saved = "Close the picker and start it again to pick another Xero folder.", False
            self.rev += 1

    def reload_hint(self):
        """How to make the game load the change. The first three saves name the whole command: ↑ only
        brings it back after it was typed once."""
        if self.settings.get("saves", 0) <= 3:
            return "Reload in the game: F11 · type reload crosshairs · Enter · F11"
        return "Reload in the game: F11 · ↑ · Enter · F11"

    def apply(self, rows=None, base=None, style=None, fields=None, **_):
        """Give rows a crosshair (base) in a style. With fields, only those style values change and every
        weapon keeps its own crosshair and the rest of its style (colour and glow for all weapons)."""
        with self.lock:
            self.refresh()
            rows = [i for i in rows or [] if i in self.rows]
            if not rows:
                raise UserError("Pick a weapon on the left first.")
            if base is not None and base not in self.info:
                raise UserError(f"{base} is not in the crosshairs folder any more.")
            clean = clean_style(style) if style is not None else None
            if clean and fields:
                keep = [k for k in fields if k in clean]
                styles = {iid: {**self.style_of(iid), **{k: clean[k] for k in keep}} for iid in rows}
            else:
                styles = {iid: clean or self.style_of(iid) for iid in rows}
            try:
                self.write_changes({iid: self.realise(base or self.base_of(iid), styles[iid]) for iid in rows})
                still = [iid for iid in rows if not is_plain(styles[iid]) and animated(str(IMG_DIR / self.base_of(iid)), self.file_version(self.base_of(iid)))]
                if still and len(still) == len(rows):
                    self.message = f"{crosshair_name(self.base_of(rows[0]))} is animated: it keeps its own colours. " + self.reload_hint()
            except PermissionError as err:
                raise UserError(NOT_WRITABLE) from err
            except (OSError, ValueError) as err:
                raise UserError(f"Couldn't save: {err}") from err

    def undo(self, **_):
        with self.lock:
            self.refresh()
            if not self.undo_stack:
                raise UserError("Nothing to undo.")
            step = self.undo_stack[-1]  # taken off only once it worked
            if isinstance(step, tuple) and step[0] == "removed":  # bring removed crosshairs back
                back = 0
                try:
                    for gone, home in step[1]:
                        if gone.is_file() and not home.exists():
                            gone.replace(home)
                            back += 1
                except OSError as err:
                    raise UserError(f"Couldn't restore: {err}") from err
                self.undo_stack.pop()
                favs = self.settings["favourites"]
                for name in step[2]:
                    if name not in favs:
                        favs.append(name)
                self.save_settings()
                self.refresh()
                name = step[1][0][1].name
                self.message = f"Restored {name}." if back else f"{name} wasn't in crosshairs\\{REMOVED} any more."
                self.saved = False
            else:
                info = self.undo_info()
                try:
                    write_xml(step)
                except OSError as err:
                    raise UserError(f"Couldn't undo: {err}") from err
                self.undo_stack.pop()
                self.load_xml()
                what = f": {info['text']}" if info and info.get("id") else ""
                self.last_rows = {info["id"]} if info and info.get("id") else set()
                self.message, self.saved = f"Undone{what}. " + self.reload_hint(), True
            self.rev += 1

    def remove(self, name=None, **_):
        """Take a crosshair out of the collection: its file (and its colour/glow copies) move to
        crosshairs/_removed. Crosshairs a weapon or a loadout uses stay."""
        with self.lock:
            self.refresh()
            f = self.info.get(name)
            if not f:
                raise UserError("That crosshair is gone already.")
            if f["two_tone"]:
                files = [name]
            else:  # the tile stands for its shape: the plain, colour and glow copies go together
                files = [m["name"] for m in self.members.get(f["shape"], [f]) if m["name"] == name or not m["two_tone"]]
            gen = self.settings["generated"]
            used = lambda path: (gen[path]["base"] if path in gen else path) in files
            for row in self.rows.values():
                if used(row["path"]):
                    raise UserError(f"{name} is in use ({row['weapon']}). Pick another crosshair for it first.")
            for loadout, rows in self.settings.get("loadouts", {}).items():
                if any(used(path) for path in rows.values()):
                    raise UserError(f"{name} is part of your loadout {loadout}. Delete or replace that loadout first.")
            folder = IMG_DIR / REMOVED
            moved = []
            try:
                folder.mkdir(exist_ok=True)
                for n in files:
                    target = folder / n
                    stem, k = target.stem, 2
                    while target.exists():
                        target = folder / f"{stem} ({k}){target.suffix}"
                        k += 1
                    for wait in (0.05, 0.1, 0.2, 0.4, 0):  # the page may just be loading the picture
                        try:
                            (IMG_DIR / n).replace(target)
                            break
                        except PermissionError:
                            if not wait:
                                raise
                            time.sleep(wait)
                    moved.append((target, IMG_DIR / n))
            except OSError as err:  # all or nothing: put back what was moved already
                for gone, home in reversed(moved):
                    try:
                        gone.replace(home)
                    except OSError:
                        pass
                raise UserError(f"Couldn't remove {name}: it may be open in another program ({err.strerror or err}).") from err
            favs = self.settings["favourites"]
            unfaved = [n for n in files if n in favs]
            self.settings["favourites"] = [n for n in favs if n not in files]
            self.save_settings()
            self.undo_stack.append(("removed", moved, unfaved))
            self.refresh()
            extra = f" and {len(files) - 1} colour copies" if len(files) > 1 else ""
            self.message, self.saved = f"Removed {name}{extra} (moved to crosshairs\\{REMOVED}). Undo brings it back.", False
            self.rev += 1

    def select(self, rows=None, **_):
        with self.lock:
            self.selected = [i for i in rows or [] if i in self.rows]
            if self.saved and self.last_rows and not self.last_rows & set(self.selected):
                self.message, self.saved = HINT, False  # the last change was another weapon's
            self.rev += 1

    def set_tab(self, tab=None, **_):
        with self.lock:
            if tab in TABS or tab == FAV_TAB:
                self.settings["tab"] = tab
                self.save_settings()

    def favourite(self, name=None, **_):
        with self.lock:
            favs = self.settings["favourites"]
            if name in favs:
                favs.remove(name)
            elif name in self.info:
                favs.append(name)
            self.save_settings()

    def sort_scenes(self):
        """Calm backgrounds for the preview, so the crosshair is easy to see: one dark, one medium-bright."""
        known = self.settings.get("shot_scene", {})
        stats = {p.name: known[p.name] for p in self.shots if p.name in known}
        for p in self.shots:
            if p.name not in stats:
                try:
                    stats[p.name] = scene_stats(p)
                except Exception:
                    continue
        calm_limit = sorted(v[1] for v in stats.values())[len(stats) * 2 // 5] if stats else 0
        calm = sorted((n for n, v in stats.items() if v[1] <= calm_limit), key=lambda n: stats[n][1])
        dark = [n for n in calm if 8 <= stats[n][0] < 60] or calm
        medium = [n for n in calm if 60 <= stats[n][0] <= 120] or calm
        with self.lock:
            self.settings.pop("shot_light", None)
            self.settings["shot_scene"] = stats
            self.dark_scenes, self.medium_scenes = dark, medium
            self.rev += 1
            self.save_settings()

    def scene_pairs(self):
        """Number of background pairs the preview can step through."""
        if len(self.targets) >= 2:
            return len(self.targets) // 2
        return max(1, len(self.medium_scenes), len(self.dark_scenes))

    def own_background(self):
        """Your own preview picture (file name in BG_DIR), if you picked one."""
        name = self.settings.get("background")
        return name if name and (BG_DIR / name).is_file() else None

    def set_background(self, data=None, **_):
        """Use a picture you picked as the preview background (data: the file as a data: URL), or None to go back."""
        import base64
        with self.lock:
            if not data:
                self.settings.pop("background", None)
            else:
                try:
                    raw = base64.b64decode(str(data).split(",", 1)[-1])
                    with Image.open(io.BytesIO(raw)) as im:
                        im = im.convert("RGB")
                    name = f"own_{hashlib.md5(raw).hexdigest()[:10]}.jpg"
                    BG_DIR.mkdir(parents=True, exist_ok=True)
                    im.save(BG_DIR / name, "JPEG", quality=92)
                except (OSError, ValueError, Image.DecompressionBombError) as err:
                    raise UserError("That file is not a picture the picker can read.") from err
                for old in BG_DIR.glob("own_*.jpg"):
                    if old.name != name:
                        try:
                            old.unlink()
                        except OSError:
                            pass
                self.settings["background"] = name
            self.save_settings()
            self.rev += 1

    def scene_names(self):
        """The backgrounds for the preview: your own picture, players to aim at, or calm spots if those screenshots are gone."""
        own = self.own_background()
        if own:
            return {"scenes": ["@" + own], "ownBackground": True}
        if not self.shots:
            return {"scenes": [""], "noShots": True}
        ids = list(self.targets)
        if len(ids) >= 2:
            k = self.shot_pair % self.scene_pairs()
            return {"scenes": ids[2 * k:2 * k + 2]}
        medium, dark = self.medium_scenes, self.dark_scenes
        if not medium or not dark:
            name = self.shots[0].name if self.shots else ""
            return {"scenes": [name, name]}
        return {"scenes": [medium[self.shot_pair % len(medium)], dark[self.shot_pair % len(dark)]]}

    def step_shot(self, step=1, **_):
        with self.lock:
            if self.shots and not self.own_background():
                self.shot_pair = (self.shot_pair + int(step)) % self.scene_pairs()
                self.settings["shot_pair"] = self.shot_pair
                self.save_settings()

    def set_theme(self, theme=None, **_):
        with self.lock:
            if theme in THEMES:
                self.settings["theme"] = theme
                self.save_settings()

    def set_toast(self, on=True, **_):
        with self.lock:
            self.settings["toast"] = bool(on)
            self.save_settings()

    def close(self):
        """Delete generated files nothing points to any more. Kept: what the XML, its backups (.bak, .orig)
        and the undo steps use. The recipes stay in the settings, so a deleted file can be drawn again
        when a restored backup needs it."""
        with self.lock:
            try:
                texts = [read_xml()]
            except OSError:
                return
            for backup in (BACKUP, ORIGINAL):
                try:
                    texts.append(backup.read_text(encoding="utf-8"))
                except OSError:
                    pass
            texts += [step for step in self.undo_stack if isinstance(step, str)]
            referenced = {path for text in texts for _, _, path in parse_slots(text)}
            referenced |= {path for rows in self.settings.get("loadouts", {}).values() for path in rows.values()}
            for name in list(self.settings["generated"]):
                if name not in referenced:
                    try:
                        (IMG_DIR / name).unlink(missing_ok=True)
                    except OSError:
                        pass
            self.save_settings()

    # ---------- hotkeys ----------

    def cycle_tiles(self, tinted):
        tab = self.settings.get("tab")
        tab = tab if tab in TABS or tab == FAV_TAB else "Crosses"
        favs = self.settings["favourites"]
        return [t for t in self.tiles if (t["name"] in favs if tab == FAV_TAB else t["kind"] == tab)
                and not (tinted and t["extra"])]

    def hotkey(self, action):
        """Run a global hotkey; returns (popup text, file to show) or None."""
        with self.lock:
            rows = self.selected or list(self.rows)[:1]
            if not rows:
                return None
            label = self.rows[rows[0]]["weapon"] if len(rows) == 1 else f"{len(rows)} weapons"
            step = 1 if action.startswith("next") else -1
            if action.endswith("weapon"):
                order = list(self.rows)
                iid = order[(order.index(rows[0]) + step) % len(order)]
                self.selected = [iid]
                self.rev += 1
                return f"{self.rows[iid]['weapon']}: {self.display(self.rows[iid]['path'])}", self.rows[iid]["path"]
            style = self.style_of(rows[0])
            if action.endswith("colour"):
                names = [name for name, _ in COLOUR_CYCLE]
                i = names.index(style["name"]) if style["name"] in names else 0
                name, changes = COLOUR_CYCLE[(i + step) % len(COLOUR_CYCLE)]
                was_look = any(style["name"] == look for look, _ in LOOKS)
                style = {**style, **({"glow": 0} if was_look else {}), **changes, "name": name}
                if name == "original":
                    style = {**PLAIN, "scale": style["scale"]}
                self.apply(rows, style=style)
                return f"{label}: {name}  ·  F11", self.rows[rows[0]]["path"]
            tiles = self.cycle_tiles(bool(style["colour"]))
            if not tiles:
                return "Nothing to cycle through in this tab", None
            base = self.base_of(rows[0])
            shape = self.info.get(base, {}).get("shape")
            at = next((i for i, t in enumerate(tiles) if t["name"] == base), None)
            if at is None:
                at = next((i for i, t in enumerate(tiles) if t["shape"] == shape), None)
            at = (at + step) % len(tiles) if at is not None else 0
            self.apply(rows, base=tiles[at]["name"], style=style)
            path = self.rows[rows[0]]["path"]
            return f"{label}: {self.display(path)}  ({at + 1}/{len(tiles)})  ·  F11", path

    # ---------- pictures ----------

    def cached(self, key, make):
        with self.lock:
            if key in self.images:
                self.images.move_to_end(key)
                return self.images[key]
        data = make()
        with self.lock:
            self.images[key] = data
            while len(self.images) > 3000:
                self.images.popitem(last=False)
        return data

    def known_file(self, name):
        """Only files the picker knows about are ever served."""
        with self.lock:
            known = name in self.info or name in self.settings["generated"] or any(r["path"] == name for r in self.rows.values())
        if not known or Path(name).name != name:
            return None
        path = IMG_DIR / name
        return path if path.is_file() else None

    def screen_picture(self, path, mtime, side):
        """A file at a size the game square (or a tile) needs; the last 150 are kept (about 50 MB at most)."""
        key = (str(path), mtime, side)
        with self.lock:
            if key in self.screens:
                self.screens.move_to_end(key)
                return self.screens[key]
        im = source(str(path), mtime)
        # the game's own size always as the game draws it; only tiles are larger than their picture
        im = enlarge(im, side) if side > self.side and side >= 1.5 * max(im.size) else on_screen(im, side)
        with self.lock:
            self.screens[key] = im
            while len(self.screens) > 150:
                self.screens.popitem(last=False)
        return im

    def picture(self, query):
        name = query.get("f", "")
        path = self.known_file(name)
        if path is None:
            return None
        box = max(0, min(512, int(query.get("box", 0))))
        zoom = max(1, min(6, int(query.get("z") or 1)))  # tiles: 2x, and more on scaled displays
        style = clean_style(json.loads(query["s"])) if query.get("s") else None
        mtime = path.stat().st_mtime_ns

        def make():
            if animated(str(path), mtime):
                return moving_picture(path, self.side * zoom, box)
            # same order as realise(): what is shown here is what the game gets.
            # Tiles (zoom 2, 3) are drawn at that many times the game's size from the original
            # picture, with edge and line widths scaled along, so they stay smooth instead of blocky.
            im = self.screen_picture(path, mtime, self.side * zoom)
            if style and not is_plain(style):
                fitted = self.fit_style(name, style)
                im = render_style(im, {**fitted, "outline": fitted["outline"] * zoom, "line": fitted["line"] * zoom})
            return png_bytes(thumb(im, box) if box else im)

        return self.cached((name, mtime, json.dumps(style, sort_keys=True), box, zoom, self.side), make)

    def screenshot(self, name):
        if name.startswith("@"):  # your own picture: as if it filled your screen, crosshair in its middle
            path, spot = BG_DIR / Path(name[1:]).name, (0.5, 0.5)
            if not path.is_file():
                return None
        else:
            spot = self.targets.get(name, (0.73, 0.47))
            name = name.split("#")[0]
            path = next((p for p in self.shots if p.name == name), None)
            if path is None:
                return None

        def make():
            im = open_rgba(path).convert("RGB")
            # A piece around a player (TARGETS) or beside the screen centre, where an old crosshair is
            # burnt into the picture. Scaled to the game's resolution, so the crosshair has the right size.
            zoom = im.height / self.game_height
            cx, cy = im.width * spot[0], im.height * spot[1]
            half_w, half_h = PREVIEW_W * zoom / 2, PREVIEW_H * zoom / 2
            part = im.crop((round(cx - half_w), round(cy - half_h), round(cx + half_w), round(cy + half_h)))
            if part.size != (PREVIEW_W, PREVIEW_H):
                part = part.resize((PREVIEW_W, PREVIEW_H), Image.BICUBIC)
            buf = io.BytesIO()
            part.save(buf, "JPEG", quality=92)
            return buf.getvalue()

        return self.cached(("shot", str(path), spot), make)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    POSTS = {"/api/apply": "apply", "/api/undo": "undo", "/api/select": "select", "/api/tab": "set_tab",
             "/api/favourite": "favourite", "/api/shot": "step_shot", "/api/toast": "set_toast", "/api/theme": "set_theme",
             "/api/remove": "remove", "/api/background": "set_background", "/api/loadout": "loadout",
             "/api/game_folder": "change_game_folder",
             "/api/game_height": "set_game_height",
             "/api/weapons": "set_weapons"}

    def log_message(self, *_):
        pass

    def allowed(self):
        """Only the picker's own page may talk to this server, not other websites open in a browser."""
        port = self.server.server_address[1]
        origins = (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}") and (origin is None or origin in origins)

    def reply(self, body, ctype="application/json", code=200, cache=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return self.reply({"error": "forbidden"}, code=403)
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        picker = self.server.picker
        try:
            if url.path == "/":
                return self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/rev":
                self.server.last_seen = time.monotonic()
                picker.refresh()
                return self.reply({"rev": picker.rev, "app": "xero-crosshair-picker", "version": self.server.version})
            if url.path == "/api/state":
                picker.refresh()
                return self.reply(picker.state())
            if url.path == "/img":
                data = picker.picture(query)
                return self.reply(data, "image/png", cache=True) if data else self.reply({"error": "not found"}, code=404)
            if url.path == "/shot":
                data = picker.screenshot(query.get("n", ""))
                return self.reply(data, "image/jpeg", cache=True) if data else self.reply({"error": "not found"}, code=404)
            if url.path == "/favicon.ico" and ICON.exists():
                return self.reply(ICON.read_bytes(), "image/x-icon", cache=True)
            return self.reply({"error": "not found"}, code=404)
        except (BrokenPipeError, ConnectionError):
            return None
        except Exception:
            traceback.print_exc()
            return self.reply({"error": "Something went wrong."}, code=500)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not self.allowed() or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self.close_connection = True
            return self.reply({"error": "forbidden"}, code=403)
        if length > 80 * 2**20:  # a picture for the preview is the biggest thing the page sends
            self.close_connection = True
            return self.reply({"error": "That file is too big."}, code=413)
        raw = self.rfile.read(length)
        picker = self.server.picker
        path = urlparse(self.path).path
        try:
            if path == "/api/bye":
                self.server.bye_at = time.monotonic()
                return self.reply({})
            if path == "/api/quit":  # a newer picker was started: it takes over
                self.server.quit_requested = True
                return self.reply({})
            method = self.POSTS.get(path)
            if not method:
                return self.reply({"error": "not found"}, code=404)
            result = {}
            try:
                result = getattr(picker, method)(**json.loads(raw or b"{}")) or {}
            except UserError as err:
                result = {"error": str(err)}
            return self.reply({**result, "state": picker.state()})
        except (BrokenPipeError, ConnectionError):
            return None
        except Exception:
            traceback.print_exc()
            return self.reply({"error": "Something went wrong."}, code=500)


class PickerServer(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows it would let a second picker share the port
    daemon_threads = True
    request_queue_size = 64
    picker = None
    last_seen = 0.0
    bye_at = None
    version = ""
    quit_requested = False

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):  # closing the window resets its connections
            traceback.print_exc()


class HotkeyThread(threading.Thread):
    """Registers the global hotkeys and puts their action names on a queue."""

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.failed = []
        self.ready = threading.Event()
        self.thread_id = None

    def run(self):
        user32 = ctypes.windll.user32
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        for hid, (mods, vk, _) in HOTKEYS.items():
            if not user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                self.failed.append(hid)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in HOTKEYS:
                self.events.put(HOTKEYS[msg.wParam][2])
        for hid in HOTKEYS:
            user32.UnregisterHotKey(None, hid)

    def stop(self):
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


class Toast:
    """Click-through, never-focused popup at the top of the screen, for the hotkeys.

    It stays mapped and is shown/hidden through its opacity, so it never takes
    focus from the game. Not visible over exclusive fullscreen.
    """

    def __init__(self, root):
        self.win = tk.Toplevel(root, bg="#ff4fa3")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True, "-alpha", 0.0)
        self.label = tk.Label(self.win, bg="#131418", fg="#ececf1", font=("Segoe UI Semibold", 13),
                              padx=16, pady=10, compound="left")
        self.label.pack(padx=2, pady=2)
        self.win.update_idletasks()
        try:
            hwnd = int(self.win.wm_frame(), 16)
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
            # NOACTIVATE | TOOLWINDOW | TRANSPARENT (click-through) | LAYERED
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80 | 0x20 | 0x80000)
        except Exception:
            pass
        self.job = None

    def show(self, text, path=None):
        image = None
        if path and path.is_file():
            try:
                tile = Image.new("RGBA", (64, 64), (35, 37, 43, 255))
                tile.alpha_composite(thumb(open_rgba(path), 64))
                image = ImageTk.PhotoImage(tile, master=self.win)
            except Exception:
                image = None
        self.label.configure(text="  " + text, image=image or "")
        self.label.image = image
        self.win.update_idletasks()
        x = (self.win.winfo_screenwidth() - self.win.winfo_reqwidth()) // 2
        self.win.geometry(f"+{x}+60")
        self.win.attributes("-topmost", True, "-alpha", 0.94)
        if self.job:
            self.win.after_cancel(self.job)
        self.job = self.win.after(1800, lambda: self.win.attributes("-alpha", 0.0))


def find_browser():
    roots = [os.environ.get(k) for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for root in roots:
            if root and (Path(root) / rel).is_file():
                return str(Path(root) / rel)
    return None


def open_window(url):
    """Open the page in its own app window (no tabs or address bar) with a private browser profile."""
    exe = find_browser()
    if not exe:
        webbrowser.open(url)
        return None
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={DATA_DIR / 'browser'}", "--window-size=1320,900",
                             "--no-first-run", "--no-default-browser-check", "--force-device-scale-factor=1",
                             "--disable-sync", "--disable-extensions", "--disable-background-mode",
                             "--disable-features=msEdgeSidebarV2,Translate"])


def on_a_screen(x, y, w, h):
    """True when most of the window rectangle lies on a connected monitor."""
    class RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
    user32 = ctypes.windll.user32
    inside = 0
    for px, py in ((x + w // 2, y + 20), (x + 40, y + 20), (x + w - 40, y + 20), (x + w // 2, y + h // 2)):
        inside += bool(user32.MonitorFromPoint(wintypes.POINT(px, py), 0))  # MONITOR_DEFAULTTONULL
    return inside >= 3


def close_native():
    try:
        import webview
        for w in list(webview.windows):
            w.destroy()
    except Exception:
        traceback.print_exc()


def native_window(url, webview, picker):
    """Show the page in a native window (WebView2); returns when the window is closed.

    The window opens where and how big it was last time (crosshair_picker.json, "window").
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    place = dict(picker.settings.get("window") or {})
    size = {"width": 1320, "height": 900}
    try:  # first start: in the middle of the main screen
        size.update(x=max(0, (ctypes.windll.user32.GetSystemMetrics(0) - 1320) // 2),
                    y=max(0, (ctypes.windll.user32.GetSystemMetrics(1) - 900) // 2 - 20))
    except Exception:
        pass
    try:
        x, y, w, h = (int(place[k]) for k in ("x", "y", "w", "h"))
        if w >= 1024 and h >= 700 and on_a_screen(x, y, w, h):
            size = {"x": x, "y": y, "width": w, "height": h}
    except (KeyError, TypeError, ValueError):
        pass
    window = webview.create_window("Crosshair Picker", url, **size, min_size=(1024, 700),
                                   maximized=bool(place.get("max")), background_color="#131418",
                                   hidden=os.environ.get("CROSSHAIR_PICKER_HIDDEN") == "1")
    normal = {"x": size.get("x"), "y": size.get("y"), "w": size["width"], "h": size["height"]}
    state = {"max": bool(place.get("max")), "min": False}

    def moved(x, y):
        if not state["max"] and not state["min"] and x > -30000:
            normal.update(x=x, y=y)

    def resized(w, h):
        if not state["max"] and not state["min"] and w >= 200:
            normal.update(w=w, h=h)

    def maximized():
        state.update(max=True, min=False)

    def restored():
        state.update(max=False, min=False)

    def minimized():
        state["min"] = True

    def closing():
        if normal["x"] is None:  # never moved: remember where Windows put it
            try:
                normal.update(x=window.x, y=window.y)
            except Exception:
                pass
        with picker.lock:
            picker.settings["window"] = {**normal, "max": state["max"]}
            picker.save_settings()

    window.events.moved += moved
    window.events.resized += resized
    window.events.maximized += maximized
    window.events.restored += restored
    window.events.minimized += minimized
    window.events.closing += closing
    window.events.closed += closing
    webview.start(private_mode=False, storage_path=str(DATA_DIR / "webview"),
                  icon=str(ICON) if ICON.is_file() else None)


def code_version():
    """Identity of this picker's code: page and backend."""
    digest = hashlib.md5(PAGE.read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()[:12]


try:
    CODE = code_version()
except OSError:
    CODE = "0"


def running_version(port):
    from urllib.request import urlopen
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/rev", timeout=2) as r:
            data = json.load(r)
            return data.get("version", "old") if data.get("app") == "xero-crosshair-picker" else None
    except Exception:
        return None


def ask_to_quit(port):
    """Ask an older running picker to close; True when its port is free again."""
    from urllib.request import Request, urlopen
    try:
        urlopen(Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST",
                        headers={"Content-Type": "application/json"}), timeout=2).read()
    except Exception:
        return False
    for _ in range(40):
        time.sleep(0.25)
        try:
            PickerServer(("127.0.0.1", port), Handler).server_close()
            return True
        except OSError:
            continue
    return False


def focus_existing():
    """Bring an open picker window to the front (you started the picker again)."""
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, "Crosshair Picker")
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def run(server):
    """Shows the window and runs until it is closed. Tk only runs the hotkey popup."""
    try:
        import webview
    except ImportError:
        webview = None
    picker = server.picker
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    events = queue.Queue()
    hotkeys = None
    if picker.settings.get("hotkeys"):  # off unless "hotkeys": true in crosshair_picker.json
        hotkeys = HotkeyThread(events)
        hotkeys.start()
        hotkeys.ready.wait(2)
        if hotkeys.failed:
            print("Some hotkeys are taken by another program.")
    if webview is None:
        window = open_window(url)
        server.last_seen = time.monotonic() + 15  # give the window time to open
        popup_loop(server, events, window=window)
    else:
        # pywebview needs the main thread, so the popup gets its own.
        closed = threading.Event()
        popup = threading.Thread(target=popup_loop, args=(server, events), kwargs={"closed": closed}, daemon=True)
        popup.start()
        try:
            native_window(url, webview, picker)
            failed = False
        except Exception:  # no WebView2 or a broken one: an Edge/Chrome app window instead
            traceback.print_exc()
            failed = True
        finally:
            closed.set()
            popup.join(3)
        if failed:
            window = open_window(url)
            server.last_seen = time.monotonic() + 15
            popup_loop(server, events, window=window)
    if hotkeys:
        hotkeys.stop()
    picker.close()
    server.shutdown()


def popup_loop(server, events, window=None, closed=None):
    """Hotkey popup. Ends when `closed` is set (native window) or the browser window is gone."""
    picker = server.picker
    root = tk.Tk()
    root.withdraw()
    toast = Toast(root)
    last_tick = [time.monotonic()]
    asked = [False]

    def tick():
        now = time.monotonic()
        if now - last_tick[0] > 5:  # the PC was asleep: the page had no chance to report in
            server.last_seen = now
            server.bye_at = None
        last_tick[0] = now
        try:
            while True:
                action = events.get_nowait()
                try:
                    result = picker.hotkey(action)
                except UserError as err:
                    result = (str(err), None)
                if result and picker.settings.get("toast", True):
                    toast.show(result[0], IMG_DIR / result[1] if result[1] else None)
        except queue.Empty:
            pass
        if server.quit_requested and closed is not None and not asked[0]:
            asked[0] = True
            close_native()
        if closed is not None:
            done = closed.is_set()
        else:
            silent = now - server.last_seen
            closed_page = server.bye_at is not None and now - server.bye_at > 3 and server.last_seen < server.bye_at
            browser_gone = window is not None and window.poll() is not None and silent > 8
            done = closed_page or browser_gone or silent > 120 or server.quit_requested
            if server.quit_requested and window is not None and window.poll() is None:
                window.terminate()
        if done:
            root.quit()
            return
        root.after(100, tick)

    tick()
    root.mainloop()
    root.destroy()


def ask_game_folder():
    """First start of the shared app: the player picks the Xero folder once (it is remembered)."""
    from tkinter import filedialog, messagebox
    win = tk.Tk()
    win.withdraw()
    try:
        win.iconbitmap(str(ICON))
    except tk.TclError:
        pass
    messagebox.showinfo("Crosshair Picker", "Pick your Xero folder: the one with the folders \"xml\" and \"crosshairs\" in it.\n\n"
                        "You only need to do this once.", parent=win)
    try:
        while True:
            picked = filedialog.askdirectory(parent=win, title="Pick your Xero folder", mustexist=True)
            if not picked:
                return None
            picked = Path(picked)
            try:  # also fine: its crosshairs or xml folder, or the folder that holds it
                near = [picked, picked.parent] + sorted(p for p in picked.iterdir() if p.is_dir())
            except OSError:
                near = [picked, picked.parent]
            found = next((p for p in near if is_game_folder(p)), None)
            if found:
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    GAME_FILE.write_text(str(found), encoding="utf-8")
                except OSError:
                    pass  # then it asks again at the next start
                return found
            if not messagebox.askretrycancel("Crosshair Picker", f"{picked}\n\nis not the Xero folder: it needs the folders "
                                             "\"xml\" (with crosshairs.xml) and \"crosshairs\".", parent=win):
                return None
    finally:
        win.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    if not is_game_folder(ROOT):
        if os.environ.get("CROSSHAIR_PICKER_HIDDEN") == "1":  # a test run: never put a dialog on the screen
            raise SystemExit(f"No Xero folder found (looked in {ROOT} and {GAME_FILE}).")
        folder = ask_game_folder()
        if not folder:
            return
        set_game_folder(folder)
    version = code_version()
    try:
        server = PickerServer(("127.0.0.1", PORT), Handler)
    except OSError:
        running = running_version(PORT)
        for _ in range(30):  # the other one may still be starting up: wait for it to answer
            if running is not None:
                break
            time.sleep(0.5)
            running = running_version(PORT)
        if running is None:  # something else holds the port: say so, never run a second picker on the side
            if os.environ.get("CROSSHAIR_PICKER_HIDDEN") != "1":
                ctypes.windll.user32.MessageBoxW(None, f"Port {PORT} is in use by another program, so the picker can't start.\n\n"
                                                 "Close the other program or restart Windows and try again.", "Crosshair Picker", 0x30)
            return
        if running == version:  # the same picker is already open: show it
            if not focus_existing():
                open_window(f"http://127.0.0.1:{PORT}/")
            return
        # An older picker (the code changed since it started) makes way, so you see the new one.
        free = running is not None and ask_to_quit(PORT)
        server = PickerServer(("127.0.0.1", PORT if free else 0), Handler)
    server.version = version
    server.picker = Picker()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run(server)


if __name__ == "__main__":
    if sys.stderr is None:  # pythonw has no console: keep errors in a log file
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(DATA_DIR / "log.txt", "a", encoding="utf-8", buffering=1)
    try:
        main()
    except Exception:
        traceback.print_exc()
        ctypes.windll.user32.MessageBoxW(None, f"The picker ({VERSION}) hit an error and has to close.\n\n"
                                         f"Details (to send to whoever gave you the picker):\n{DATA_DIR / 'log.txt'}\n\n"
                                         + traceback.format_exc()[-800:], "Crosshair Picker", 0x10)
