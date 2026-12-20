"""Builds "Crosshair Picker.exe" (own window, no Python or Edge needed to start it).

    python build_app.py            your own app (reads the picker from this folder)
    python build_app.py --share    a zip to give to other players

The exe is only a starter: Python, Pillow, numpy and pywebview are inside it, the
picker itself (crosshair_picker.pyw / .html) is read from this folder at every
start. Changes to those two files therefore need no rebuild; a rebuild is only
needed when crosshair_picker.pyw imports a new module.

Everything big goes to ~\\Apps\\CrosshairPicker (not into OneDrive):
    build\\venv   Python environment used for building
    app\\         the finished program (Crosshair Picker.exe)
Shortcuts are put on the desktop and in the start menu.

--share builds a separate app with the picker inside it, so it runs on any PC: at its
first start it asks for the Xero folder (remembered after that). Result:
~\\Apps\\CrosshairPicker\\share\\Crosshair Picker.zip (unzip, start "Crosshair Picker.exe").
Only the picker's own three files go into it, nothing else from this folder.
"""
import ast
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "crosshair_picker.pyw"
ICON = HERE / "crosshair_picker.ico"
BASE = Path.home() / "Apps" / "CrosshairPicker"
BUILD = BASE / "build"
VENV = BUILD / "venv"
PY = VENV / "Scripts" / "python.exe"
NAME = "Crosshair Picker"
PACKAGES = ["pywebview==6.2.1", "pyinstaller==6.22.3", "numpy==1.26.4", "pillow==10.4.0"]

LAUNCHER = '''"""Starts the Xero crosshair picker from the game folder (written by build_app.py)."""
import ctypes
import os
import runpy
import sys
from pathlib import Path

{imports}

FOLDER = Path({folder!r})


def main():
    here = Path(sys.executable).parent
    folder = Path(os.environ.get("CROSSHAIR_PICKER_DIR") or (here if (here / "crosshair_picker.pyw").is_file() else FOLDER))
    script = folder / "crosshair_picker.pyw"
    if not script.is_file():
        ctypes.windll.user32.MessageBoxW(None, f"crosshair_picker.pyw not found in\\n{{folder}}\\n\\nRun build_app.py again.",
                                         "Crosshair Picker", 0x10)
        return
    os.chdir(folder)
    sys.stdout = sys.stderr = None  # no console: the picker then writes errors to its log file
    try:
        runpy.run_path(str(script), run_name="__main__")
    except ModuleNotFoundError as err:  # the picker now needs a module this exe does not contain
        ctypes.windll.user32.MessageBoxW(None, f"The picker needs a module this app does not contain yet ({{err.name}}).\\n\\n"
                                         f"Rebuild the app once:\\npython build_app.py\\n(in {{folder}})", "Crosshair Picker", 0x10)


main()
'''


SHARE_LAUNCHER = '''"""Starts the Xero crosshair picker packed inside this app (written by build_app.py --share)."""
import os
import runpy
import sys
from pathlib import Path

{imports}


def main():
    script = Path(sys._MEIPASS) / "crosshair_picker.pyw"
    os.chdir(script.parent)
    sys.stdout = sys.stderr = None  # no console: the picker then writes errors to its log file
    runpy.run_path(str(script), run_name="__main__")


main()
'''

README = r"""Crosshair Picker for Xero
=========================

1. Unzip this folder into a folder of your own, e.g. Documents ("Program Files" needs admin rights).
2. Start "Crosshair Picker.exe". If Windows warns ("Windows protected your PC"): More info -> Run anyway.
3. The first time, pick your Xero folder: the one with the folders "xml" and "crosshairs" in it.

Pick a weapon on the left, move over a crosshair to see it on a game screenshot,
click it to use it. Your choice is saved into xml\crosshairs.xml in the Xero folder.

Then reload the crosshairs in the game: press F11, type   reload crosshairs   press Enter, F11.
(After the first time, the Up arrow brings the command back.)

Your own crosshairs: put PNG files into the "crosshairs" folder, they show up right away.
"Picture..." at the top shows the preview on a picture of your own.

To go back to how it was: copy xml\crosshairs.xml.orig over xml\crosshairs.xml
(the picker keeps your original there before its first change).
Crosshairs you remove with the x on a tile are moved to crosshairs\_removed.

Windows may warn about an unknown app the first time: "More info" -> "Run anyway".
"""


def run(*args):
    print(">", " ".join(str(a) for a in args))
    subprocess.run([str(a) for a in args], check=True)


def modules_of(path):
    """Every module the picker imports (also inside functions), so PyInstaller packs them."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names if node.module in ("PIL", "tkinter"))
    return sorted(found | {"webview"})


def shortcut(link, target):
    ps = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}'); "
          f"$s.TargetPath = '{target}'; $s.WorkingDirectory = '{target.parent}'; "
          f"$s.IconLocation = '{target},0'; $s.Description = 'Xero crosshair picker'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def share(imports):
    """A stand-alone app with the picker inside, zipped for other players."""
    out = BASE / "share"
    launcher = BUILD / "crosshair_picker_share.py"
    launcher.write_text(SHARE_LAUNCHER.format(imports=imports), encoding="utf-8")
    data = [a for f in ("crosshair_picker.pyw", "crosshair_picker.html", "crosshair_picker.ico")
            for a in ("--add-data", f"{HERE / f};.")]
    run(PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", NAME,
        "--icon", ICON, "--distpath", BUILD / "dist_share", "--workpath", BUILD / "work_share", "--specpath", BUILD,
        *data, launcher)
    folder = out / NAME
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(BUILD / "dist_share" / NAME, folder)
    (folder / "README.txt").write_text(README, encoding="utf-8")
    archive = out / f"{NAME}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.rglob("*")):
            z.write(f, Path(NAME) / f.relative_to(folder))
    print(f"\nFertig: {archive} ({archive.stat().st_size // 2**20} MB)")


def main():
    if not PY.is_file():
        run(sys.executable, "-m", "venv", VENV)
    run(PY, "-m", "pip", "install", "-q", "--disable-pip-version-check", *PACKAGES)

    imports = "\n".join(f"import {m}  # noqa: F401" for m in modules_of(SCRIPT))
    if "--share" in sys.argv:
        return share(imports)
    launcher = BUILD / "crosshair_picker_app.py"
    launcher.write_text(LAUNCHER.format(imports=imports, folder=str(HERE)), encoding="utf-8")

    dist = BASE / "app"
    run(PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", NAME,
        "--icon", ICON, "--distpath", BUILD / "dist", "--workpath", BUILD / "work", "--specpath", BUILD, launcher)

    shutil.rmtree(dist, ignore_errors=True)
    shutil.copytree(BUILD / "dist" / NAME, dist)
    exe = dist / f"{NAME}.exe"

    desktop = Path(subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                                  capture_output=True, text=True, check=True).stdout.strip())
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for folder in (desktop, start_menu):
        shortcut(folder / f"{NAME}.lnk", exe)
    print(f"\nFertig: {exe}\nVerknüpfungen: Desktop und Startmenü")


if __name__ == "__main__":
    main()
